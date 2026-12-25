"""Event clip export with stream-copy first and OpenCV re-encode fallback."""

from __future__ import annotations

import logging
import subprocess
import tempfile
import threading
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

import cv2

from ..permissions import private_dir
from ..storage.recordings import RecordingStore, resolve_under
from ..telemetry.redaction import redact_text
from .recording import ffmpeg_path

log = logging.getLogger(__name__)


class ClipError(RuntimeError):
    pass


class ClipService:
    def __init__(
        self,
        store: RecordingStore,
        recordings_root: Path,
        *,
        ffmpeg_bin: Optional[str] = None,
        runner: Optional[Callable[..., Any]] = None,
        blur_backend=None,
        blur_backend_factory: Optional[Callable[[], Any]] = None,
    ) -> None:
        self.store = store
        self.root = Path(recordings_root)
        self._ffmpeg_bin = ffmpeg_bin
        self._runner = runner
        self.blur_backend = blur_backend
        self._blur_backend_factory = blur_backend_factory
        self._offline_backend = None
        self._backend_lock = threading.Lock()
        self._export_slots = threading.BoundedSemaphore(2)

    def close(self) -> None:
        backend = self._offline_backend
        self._offline_backend = None
        close = getattr(backend, "close", None)
        if callable(close):
            try:
                close()
            except Exception:
                pass

    def _redaction_backend(self, explicit=None):
        if explicit is not None:
            return explicit
        if self._blur_backend_factory is None:
            return self.blur_backend
        with self._backend_lock:
            if self._offline_backend is None:
                try:
                    self._offline_backend = self._blur_backend_factory()
                except Exception:
                    log.exception(
                        "could not create offline redaction backend",
                        extra={"event": "clip.redact_backend_failed"},
                    )
                    return None
            return self._offline_backend

    def segments_for_clip(
        self, camera_id: str, start: float, end: float
    ) -> List[Dict[str, Any]]:
        rows = self.store.segments(camera_id, float(start), float(end))
        available = []
        for row in rows:
            path = resolve_under(self.root, str(row.get("path") or ""))
            if path is not None and path.is_file():
                item = dict(row)
                item["abs_path"] = str(path)
                available.append(item)
        return available

    def export_clip(
        self,
        camera_id: str,
        start: float,
        end: float,
        output: Path,
        *,
        redact: bool = False,
        mode: Optional[str] = None,
        blur_backend=None,
    ) -> Dict[str, Any]:
        start = float(start)
        end = float(end)
        if end <= start:
            raise ClipError("clip end must be after clip start")
        if not self._export_slots.acquire(blocking=False):
            raise ClipError("too many concurrent clip exports; try again shortly")
        try:
            rows = self.segments_for_clip(camera_id, start, end)
            if not rows:
                raise ClipError(
                    "no recording segments cover camera %s in that time range" % camera_id
                )
            target = Path(output)
            private_dir(target.parent)
            backend = self._redaction_backend(blur_backend) if redact else None
            chosen = mode
            if chosen is None:
                if redact:
                    chosen = "reencode"
                elif ffmpeg_path(self._ffmpeg_bin):
                    chosen = "copy"
                else:
                    chosen = "reencode"
            result = None
            if chosen == "copy":
                binary = ffmpeg_path(self._ffmpeg_bin)
                if binary:
                    try:
                        result = self._export_copy(binary, rows, target)
                    except Exception as err:
                        log.warning(
                            "stream-copy clip export failed; trying re-encode: %s",
                            redact_text(str(err)),
                            extra={"event": "clip.copy_failed"},
                        )
                if result is None:
                    chosen = "reencode"
            if result is None:
                result = self._export_opencv(
                    rows, target, redact=bool(redact), blur_backend=backend
                )
            result["segments"] = len(rows)
            result["bytes"] = target.stat().st_size if target.is_file() else 0
            result["start"] = start
            result["end"] = end
            return result
        finally:
            self._export_slots.release()

    def _run(self, command: List[str]) -> Any:
        if self._runner is not None:
            return self._runner(command)
        return subprocess.run(
            command,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=300,
        )

    @staticmethod
    def _quote_concat(path: str) -> str:
        return "'" + str(path).replace("'", "'\\''") + "'"

    def _export_copy(
        self, binary: str, rows: List[Dict[str, Any]], target: Path
    ) -> Optional[Dict[str, Any]]:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            suffix=".txt",
            delete=False,
            dir=str(target.parent),
        ) as handle:
            list_path = Path(handle.name)
            for row in rows:
                handle.write(
                    "file %s\n" % self._quote_concat(row["abs_path"])
                )
        try:
            command = [
                binary,
                "-y",
                "-hide_banner",
                "-loglevel",
                "error",
                "-f",
                "concat",
                "-safe",
                "0",
                "-i",
                str(list_path),
                "-c",
                "copy",
                str(target),
            ]
            completed = self._run(command)
            if int(getattr(completed, "returncode", 1)) != 0:
                stderr = getattr(completed, "stderr", b"") or b""
                if isinstance(stderr, bytes):
                    stderr = stderr.decode("utf-8", "replace")
                raise ClipError(
                    "ffmpeg clip export failed: %s"
                    % redact_text(str(stderr).strip())[:300]
                )
            if not target.is_file() or target.stat().st_size <= 0:
                raise ClipError("ffmpeg clip export produced no output")
            return {
                "output": str(target),
                "mode": "copy",
                "redacted": False,
                "frames": 0,
            }
        finally:
            try:
                list_path.unlink()
            except OSError:
                pass

    @staticmethod
    def _mosaic(frame):
        height, width = frame.shape[:2]
        if height < 2 or width < 2:
            return frame
        small = cv2.resize(
            frame,
            (max(1, width // 16), max(1, height // 16)),
            interpolation=cv2.INTER_AREA,
        )
        return cv2.resize(small, (width, height), interpolation=cv2.INTER_NEAREST)

    def _blur_frame(self, frame, redact: bool, blur_backend) -> Any:
        if not redact:
            return frame
        rects = None
        if blur_backend is not None:
            status = getattr(blur_backend, "status", None)
            if status is not None and not bool(getattr(status, "available", True)):
                rects = None
            else:
                try:
                    rects = list(blur_backend.detect(frame) or [])
                except Exception:
                    log.exception(
                        "redaction face detector failed; blurring the full frame",
                        extra={"event": "clip.redact_fallback"},
                    )
                    rects = None
        if rects is None:
            # Detector unavailable or failed: fail safe with a fast full-frame
            # mosaic instead of an expensive full-resolution Gaussian blur.
            return self._mosaic(frame)
        if not rects:
            return frame
        output = frame.copy()
        height, width = output.shape[:2]
        for rect in rects:
            try:
                x, y, w, h = [int(value) for value in rect[:4]]
            except Exception:
                continue
            pad_x = int(w * 0.25)
            pad_y = int(h * 0.25)
            left = max(0, x - pad_x)
            top = max(0, y - pad_y)
            right = min(width, x + w + pad_x)
            bottom = min(height, y + h + pad_y)
            if right <= left or bottom <= top:
                continue
            output[top:bottom, left:right] = self._mosaic(
                output[top:bottom, left:right]
            )
        return output

    def _export_opencv(
        self,
        rows: List[Dict[str, Any]],
        target: Path,
        *,
        redact: bool,
        blur_backend,
    ) -> Dict[str, Any]:
        writer = None
        frames = 0
        try:
            for row in rows:
                capture = cv2.VideoCapture(row["abs_path"])
                try:
                    if not capture.isOpened():
                        raise ClipError(
                            "could not open recording segment %s" % row["path"]
                        )
                    if writer is None:
                        fps = float(capture.get(cv2.CAP_PROP_FPS) or 25.0)
                        if fps <= 1.0 or fps > 240.0:
                            fps = 25.0
                        ok, sample = capture.read()
                        if not ok or sample is None:
                            raise ClipError("recording segment contained no frames")
                        height, width = sample.shape[:2]
                        codec = "MJPG" if target.suffix.lower() == ".avi" else "mp4v"
                        writer = cv2.VideoWriter(
                            str(target),
                            cv2.VideoWriter_fourcc(*codec),
                            fps,
                            (int(width), int(height)),
                        )
                        if not writer.isOpened():
                            writer.release()
                            writer = None
                            raise ClipError("could not open output video writer")
                        writer.write(self._blur_frame(sample, redact, blur_backend))
                        frames += 1
                    while True:
                        ok, frame = capture.read()
                        if not ok or frame is None:
                            break
                        writer.write(self._blur_frame(frame, redact, blur_backend))
                        frames += 1
                finally:
                    capture.release()
            if writer is not None:
                writer.release()
                writer = None
            if frames <= 0 or not target.is_file():
                raise ClipError("clip export produced no frames")
            return {
                "output": str(target),
                "mode": "opencv_reencode",
                "redacted": bool(redact),
                "frames": frames,
            }
        except Exception:
            if writer is not None:
                try:
                    writer.release()
                except Exception:
                    pass
            try:
                if target.exists() and target.stat().st_size == 0:
                    target.unlink()
            except OSError:
                pass
            raise
