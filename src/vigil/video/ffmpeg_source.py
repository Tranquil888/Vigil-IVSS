"""FFmpeg rawvideo decode source with explicit hardware modes and fallback.

FFmpeg decodes to ``bgr24`` raw frames on a pipe so the display path remains
identical to :class:`OpenCVSource`. The source never claims hardware decode
until FFmpeg stderr provides evidence; failed starts fall back to OpenCV and
report that honestly.
"""

from __future__ import annotations

import logging
import subprocess
import threading
import time
from typing import Any, Callable, Dict, List, Optional

import numpy as np

from ..telemetry.redaction import redact_text
from .source import FrameSource, OpenCVSource

log = logging.getLogger(__name__)

MODE_TO_HWACCEL = {
    "auto": "auto",
    "none": "none",
    "nvdec": "cuda",
    "qsv": "qsv",
    "vaapi": "vaapi",
    "d3d11va": "d3d11va",
    "videotoolbox": "videotoolbox",
}
VAAPI_DEFAULT_DEVICE = "/dev/dri/renderD128"


def build_ffmpeg_command(
    source: str,
    *,
    mode: str = "nvdec",
    width: int = 640,
    height: int = 360,
    ffmpeg_bin: str = "ffmpeg",
    rtsp_transport: str = "tcp",
    vaapi_device: str = VAAPI_DEFAULT_DEVICE,
    fps: Optional[float] = None,
) -> List[str]:
    requested = str(mode or "none").lower()
    hwaccel = MODE_TO_HWACCEL.get(requested, "none")
    width = max(2, int(width))
    height = max(2, int(height))
    command: List[str] = [
        str(ffmpeg_bin or "ffmpeg"),
        "-hide_banner",
        "-loglevel",
        "verbose",
        "-nostdin",
    ]
    source_text = str(source)
    if source_text.lower().startswith(("rtsp://", "rtsps://")):
        command.extend(["-rtsp_transport", str(rtsp_transport or "tcp")])
    command.extend(["-hwaccel", hwaccel])
    if requested == "vaapi":
        command.extend(["-vaapi_device", str(vaapi_device or VAAPI_DEFAULT_DEVICE)])
    command.extend(["-i", source_text, "-map", "0:v:0", "-an", "-sn", "-dn"])
    filters: List[str] = []
    if fps and float(fps) > 0:
        filters.append("fps=%s" % ("%.3f" % float(fps)).rstrip("0").rstrip("."))
    if requested == "vaapi":
        filters.extend(["hwdownload", "format=nv12", "scale=%d:%d" % (width, height), "format=bgr24"])
    else:
        filters.extend(["scale=%d:%d" % (width, height), "format=bgr24"])
    if filters:
        command.extend(["-vf", ",".join(filters)])
    command.extend(
        [
            "-f",
            "rawvideo",
            "-pix_fmt",
            "bgr24",
            "pipe:1",
        ]
    )
    return command


class FFmpegSource(FrameSource):
    """Decode a stream through an FFmpeg child process with rawvideo stdout."""

    def __init__(
        self,
        source: str,
        *,
        mode: str = "auto",
        width: int = 640,
        height: int = 360,
        fps: Optional[float] = None,
        ffmpeg_bin: Optional[str] = None,
        rtsp_transport: str = "tcp",
        vaapi_device: str = VAAPI_DEFAULT_DEVICE,
        open_timeout_ms: int = 5000,
        buffer_size: int = 1,
        startup_grace_s: float = 0.25,
        close_timeout_s: float = 1.0,
        fallback: Optional[FrameSource] = None,
        popen_factory: Optional[Callable[..., Any]] = None,
    ) -> None:
        self.source = str(source)
        self.mode = str(mode or "auto").lower()
        self.width = max(2, int(width))
        self.height = max(2, int(height))
        self.fps = float(fps) if fps else None
        self.ffmpeg_bin = str(ffmpeg_bin or "").strip() or None
        self.rtsp_transport = str(rtsp_transport or "tcp")
        self.vaapi_device = str(vaapi_device or VAAPI_DEFAULT_DEVICE)
        self.open_timeout_ms = int(open_timeout_ms)
        self.buffer_size = int(buffer_size)
        self.startup_grace_s = max(0.0, float(startup_grace_s))
        self.close_timeout_s = max(0.01, float(close_timeout_s))
        self._popen_factory = popen_factory
        self._fallback = fallback
        self._owned_fallback = fallback is None
        self._process = None
        self._stderr_thread: Optional[threading.Thread] = None
        self._lock = threading.Lock()
        self._fallback_used = False
        self._fallback_opened = False
        self._decoder = ""
        self._last_error = ""
        self._status: Dict[str, Any] = {
            "requested": self.mode,
            "actual": "unknown",
            "decoder": "",
            "reason": "not opened yet",
            "fallback": False,
            "available": False,
        }

    def _set_status(
        self,
        *,
        actual: str,
        reason: str,
        decoder: str = "",
        fallback: bool = False,
        available: bool = False,
    ) -> None:
        with self._lock:
            self._status = {
                "requested": self.mode,
                "actual": actual,
                "decoder": decoder or self._decoder,
                "reason": reason,
                "fallback": bool(fallback),
                "available": bool(available),
            }

    def _ensure_fallback(self) -> FrameSource:
        if self._fallback is None:
            self._fallback = OpenCVSource(
                self.source,
                open_timeout_ms=self.open_timeout_ms,
                buffer_size=self.buffer_size,
                hw_accel=self.mode,
            )
            self._owned_fallback = True
        return self._fallback

    def _parse_stderr_line(self, line: str) -> None:
        text = str(line or "").strip()
        if not text:
            return
        lower = text.lower()
        inferred = ""
        if self.mode not in ("auto", "none"):
            if self.mode == "nvdec" and (
                "using device" in lower
                or "cuda" in lower
                or "cuvid" in lower
                or "nvdec" in lower
            ):
                inferred = "nvdec"
            elif self.mode in ("qsv", "vaapi", "d3d11va", "videotoolbox") and (
                "using device" in lower or self.mode in lower
            ):
                inferred = self.mode
        elif "cuda" in lower or "cuvid" in lower:
            inferred = "nvdec"
        elif "qsv" in lower:
            inferred = "qsv"
        elif "vaapi" in lower:
            inferred = "vaapi"
        elif "d3d11" in lower:
            inferred = "d3d11va"
        elif "videotoolbox" in lower:
            inferred = "videotoolbox"
        if inferred:
            with self._lock:
                self._decoder = inferred
                if self._process is not None:
                    self._status = {
                        "requested": self.mode,
                        "actual": inferred,
                        "decoder": inferred,
                        "reason": "FFmpeg reported: %s" % text[:180],
                        "fallback": False,
                        "available": True,
                    }

    def _read_stderr(self, process) -> None:
        stream = getattr(process, "stderr", None)
        if stream is None:
            return
        try:
            while True:
                raw = stream.readline()
                if not raw:
                    break
                if isinstance(raw, bytes):
                    line = raw.decode("utf-8", "replace")
                else:
                    line = str(raw)
                self._parse_stderr_line(line)
        except Exception:
            pass

    def _stop_process(self, process) -> None:
        if process is None:
            return
        try:
            if process.poll() is None:
                try:
                    process.terminate()
                except Exception:
                    pass
                try:
                    process.wait(timeout=self.close_timeout_s)
                except Exception:
                    try:
                        process.kill()
                    except Exception:
                        pass
                    try:
                        process.wait(timeout=2.0)
                    except Exception:
                        pass
            else:
                # Reap a process that already exited before it becomes a zombie
                # (and record the wait for fake/real subprocess cleanup tests).
                try:
                    process.wait(timeout=min(0.5, self.close_timeout_s))
                except Exception:
                    pass
        finally:
            for name in ("stdout", "stderr", "stdin"):
                stream = getattr(process, name, None)
                if stream is not None:
                    close = getattr(stream, "close", None)
                    if callable(close):
                        try:
                            close()
                        except Exception:
                            pass

    def _clear_process(self) -> None:
        process = self._process
        self._process = None
        self._stop_process(process)
        thread = self._stderr_thread
        self._stderr_thread = None
        if thread is not None and thread is not threading.current_thread():
            try:
                thread.join(timeout=0.5)
            except Exception:
                pass

    def _fallback_open(self, reason: str) -> bool:
        self._clear_process()
        self._fallback_used = True
        self._last_error = reason
        fallback = self._ensure_fallback()
        ok = False
        try:
            ok = bool(fallback.open())
        except Exception as err:
            reason = "%s; fallback failed: %s" % (reason, err)
            ok = False
        self._fallback_opened = ok
        self._set_status(
            actual="software",
            reason="FFmpeg unavailable (%s); using OpenCV software fallback" % reason,
            decoder="opencv",
            fallback=True,
            available=False,
        )
        return ok

    def open(self) -> bool:
        self.close()
        self._fallback_used = False
        self._fallback_opened = False
        self._decoder = ""
        binary = self.ffmpeg_bin
        if not binary:
            try:
                from .recording import ffmpeg_path

                binary = ffmpeg_path(None)
            except Exception:
                binary = None
        if not binary:
            return self._fallback_open("FFmpeg executable not found")
        command = build_ffmpeg_command(
            self.source,
            mode=self.mode,
            width=self.width,
            height=self.height,
            fps=self.fps,
            ffmpeg_bin=binary,
            rtsp_transport=self.rtsp_transport,
            vaapi_device=self.vaapi_device,
        )
        factory = self._popen_factory or subprocess.Popen
        try:
            process = factory(
                command,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                bufsize=0,
            )
        except Exception as err:
            return self._fallback_open("FFmpeg failed to start: %s" % err)
        self._process = process
        self._set_status(
            actual="software" if self.mode in ("none", "auto") else "unknown",
            reason="FFmpeg process started; waiting for decoder evidence",
            available=True,
        )
        thread = threading.Thread(
            target=self._read_stderr,
            args=(process,),
            name="vigil-ffmpeg-stderr",
            daemon=True,
        )
        self._stderr_thread = thread
        thread.start()
        deadline = time.monotonic() + self.startup_grace_s
        while True:
            try:
                returncode = process.poll()
            except Exception:
                returncode = None
            if returncode is not None:
                return self._fallback_open(
                    "FFmpeg exited with code %s before frames" % returncode
                )
            if time.monotonic() >= deadline:
                break
            time.sleep(0.01)
        with self._lock:
            if not self._decoder:
                actual = "software" if self.mode in ("none", "auto") else "unknown"
                self._status = {
                    "requested": self.mode,
                    "actual": actual,
                    "decoder": "",
                    "reason": "FFmpeg process started; no hardware decoder reported yet",
                    "fallback": False,
                    "available": True,
                }
        return True

    def read(self) -> Optional[np.ndarray]:
        if self._fallback_used:
            if not self._fallback_opened or self._fallback is None:
                return None
            try:
                return self._fallback.read()
            except Exception:
                return None
        process = self._process
        if process is None:
            return None
        try:
            if process.poll() is not None:
                return None
        except Exception:
            pass
        stdout = getattr(process, "stdout", None)
        if stdout is None:
            return None
        frame_bytes = self.width * self.height * 3
        chunks: List[bytes] = []
        remaining = frame_bytes
        try:
            while remaining > 0:
                chunk = stdout.read(remaining)
                if not chunk:
                    return None
                chunks.append(chunk)
                remaining -= len(chunk)
        except Exception:
            return None
        payload = b"".join(chunks)
        if len(payload) != frame_bytes:
            return None
        try:
            frame = np.frombuffer(payload, dtype=np.uint8).reshape(
                (self.height, self.width, 3)
            )
            return frame.copy()
        except Exception:
            return None

    def close(self) -> None:
        if self._fallback is not None:
            try:
                self._fallback.close()
            except Exception:
                pass
        if self._owned_fallback:
            self._fallback = None
        self._fallback_opened = False
        self._clear_process()

    def describe(self) -> str:
        return redact_text(self.source)

    def hardware_acceleration(self) -> Dict[str, Any]:
        with self._lock:
            return dict(self._status)
