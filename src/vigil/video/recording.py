"""Independent per-camera recording workers.

Recording never runs on the capture/display path. Each camera gets its own
worker: system FFmpeg stream copy first, optional PyAV stream copy second, and
an honest OpenCV re-encode fallback when no stream-copy tool is available.
"""

from __future__ import annotations

import importlib.util
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Dict, List, Optional, Set

import cv2

from ..config.models import CameraConfig, RecordConfig, VigilConfig
from ..permissions import private_dir, private_file
from ..storage.recordings import RecordingStore
from ..storage.schema import create_schema, make_engine
from ..paths import cache_dir, db_path, recordings_dir
from ..telemetry.redaction import redact_text
from .source import VIDEO_SUFFIXES, apply_analysis_stream

log = logging.getLogger(__name__)


@dataclass
class BackendStatus:
    mode: str
    available: bool
    reason: str = ""


@dataclass
class SegmentInfo:
    camera_id: str
    path: str
    abs_path: str
    start_ts: float
    end_ts: float
    size_bytes: int
    codec: str = ""
    width: int = 0
    height: int = 0
    has_audio: bool = False
    has_motion: bool = False
    has_event: bool = False
    mode: str = ""


@dataclass(frozen=True)
class FFmpegResolution:
    path: Optional[str]
    source: str


def _bundled_ffmpeg_candidates() -> List[Path]:
    """Return ffmpeg locations shipped beside or inside a frozen bundle."""
    if not getattr(sys, "frozen", False):
        return []
    executable = Path(sys.executable)
    roots: List[Path] = [executable.parent]
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        roots.append(Path(meipass))
    names = ("ffmpeg.exe", "ffmpeg") if os.name == "nt" else ("ffmpeg",)
    candidates: List[Path] = []
    for root in roots:
        for subdir in ("", "_internal", "_internal/bin", "bin", "ffmpeg"):
            folder = root / subdir if subdir else root
            for name in names:
                candidate = folder / name
                # Never follow a symlink outside the bundle root for a bundled
                # executable lookup.
                if candidate.is_file() and candidate not in candidates:
                    try:
                        candidate.resolve().relative_to(root.resolve())
                    except (OSError, ValueError):
                        continue
                    candidates.append(candidate)
    return candidates


def ffmpeg_resolution(explicit: Optional[str] = None) -> FFmpegResolution:
    """Resolve FFmpeg in priority order: config → env → bundle → PATH."""
    configured = str(explicit or "").strip()
    if configured:
        candidate = Path(configured).expanduser()
        if candidate.is_file():
            return FFmpegResolution(str(candidate), "config")
    env_value = os.environ.get("VIGIL_FFMPEG", "").strip()
    if env_value:
        candidate = Path(env_value).expanduser()
        if candidate.is_file():
            return FFmpegResolution(str(candidate), "env")
    for candidate in _bundled_ffmpeg_candidates():
        return FFmpegResolution(str(candidate), "bundled")
    found = shutil.which("ffmpeg")
    if found:
        return FFmpegResolution(str(found), "path")
    return FFmpegResolution(None, "none")


def ffmpeg_path(explicit: Optional[str] = None) -> Optional[str]:
    return ffmpeg_resolution(explicit).path


def _probe_ffmpeg_version(binary: str) -> str:
    """Best-effort short version probe; never called during config validation."""
    try:
        completed = subprocess.run(
            [str(binary), "-version"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=2.0,
        )
        text = (getattr(completed, "stdout", b"") or b"").decode("utf-8", "replace")
        first = text.splitlines()[0].strip() if text.splitlines() else ""
        return first[:200]
    except Exception:
        return ""


def media_report(
    config: Optional[VigilConfig],
    *,
    ffmpeg_bin: Optional[str] = None,
    probe_version: bool = True,
) -> Dict[str, object]:
    explicit = (
        str(ffmpeg_bin).strip()
        if ffmpeg_bin is not None and str(ffmpeg_bin).strip()
        else (
            str(config.record.ffmpeg_bin or "").strip()
            if config is not None
            else ""
        )
    )
    resolved = ffmpeg_resolution(explicit or None)
    version = _probe_ffmpeg_version(resolved.path) if resolved.path and probe_version else ""
    backends: Dict[str, Dict[str, object]] = {}
    if config is not None:
        for camera in config.cameras:
            record_config = config.record_for(camera)
            candidate = (
                str(record_config.ffmpeg_bin or "").strip()
                or explicit
                or None
            )
            status = backend_status(record_config, record_config, candidate)
            backends[camera.id] = {
                "mode": status.mode,
                "available": bool(status.available),
                "reason": status.reason,
            }
    return {
        "ffmpeg_path": resolved.path,
        "ffmpeg_source": resolved.source,
        "ffmpeg_version": version,
        "pyav_available": bool(pyav_available()),
        "record_backends": backends,
    }


def pyav_available() -> bool:
    if importlib.util.find_spec("av") is None:
        return False
    try:
        import av  # noqa: F401

        return True
    except Exception:
        return False


def backend_status(
    global_record: RecordConfig,
    camera_record: Optional[RecordConfig] = None,
    ffmpeg_bin: Optional[str] = None,
) -> BackendStatus:
    config = camera_record or global_record
    if not config.enabled or config.mode == "off":
        return BackendStatus("off", False, "recording is disabled in config")
    if config.codec == "copy":
        binary = ffmpeg_path(ffmpeg_bin)
        if binary:
            return BackendStatus(
                "ffmpeg_copy",
                True,
                "FFmpeg stream copy is available at %s" % binary,
            )
        if pyav_available():
            return BackendStatus(
                "pyav_copy", True, "PyAV stream copy is available"
            )
        if importlib.util.find_spec("cv2") is not None:
            return BackendStatus(
                "opencv_reencode",
                True,
                "FFmpeg and PyAV are unavailable; using OpenCV re-encode fallback",
            )
        return BackendStatus(
            "unavailable",
            False,
            "no recording backend is installed (install FFmpeg or PyAV)",
        )
    if importlib.util.find_spec("cv2") is not None:
        return BackendStatus(
            "opencv_reencode",
            True,
            "codec=h264 uses OpenCV re-encode fallback; stream copy is preferred",
        )
    return BackendStatus(
        "unavailable", False, "OpenCV is not available for re-encode fallback"
    )


def relative_segment_path(
    camera_id: str,
    stamp: float,
    existing: Optional[Set[str]] = None,
) -> str:
    local = time.localtime(float(stamp))
    base = time.strftime("%Y-%m-%d/%H/%M-%S", local)
    known = existing or set()
    candidate = "%s/%s.mp4" % (camera_id, base)
    if candidate not in known:
        return candidate
    counter = 1
    while True:
        candidate = "%s/%s-%d.mp4" % (camera_id, base, counter)
        if candidate not in known:
            return candidate
        counter += 1


def _safe_camera_id(camera_id: str) -> str:
    return re.sub(r"[^a-zA-Z0-9_-]+", "_", str(camera_id))


def _target_from_camera(config: VigilConfig, camera: CameraConfig) -> str:
    url = config.stream_url(camera, "record")
    if url.lower().startswith("onvif://"):
        from ..onvif import resolve_onvif_source

        return resolve_onvif_source(
            url,
            stream=config.stream_name(camera, "record"),
            timeout=min(10.0, max(1.0, config.capture.open_timeout_ms / 1000.0)),
        )
    return url


class OpenCVSegmentWriter:
    """Write frames to temp files in cache, then atomically publish MP4s."""

    def __init__(
        self,
        camera_id: str,
        recordings_root: Path,
        cache_root: Path,
        segment_s: float = 10.0,
        fps: float = 25.0,
        on_segment: Optional[Callable[[SegmentInfo], None]] = None,
        filename_for: Optional[Callable[[float, Set[str]], str]] = None,
    ) -> None:
        self.camera_id = str(camera_id)
        self.recordings_root = Path(recordings_root)
        self.cache_root = Path(cache_root)
        self.segment_s = max(0.1, float(segment_s))
        self.fps = max(1.0, float(fps or 25.0))
        self.on_segment = on_segment
        self.filename_for = filename_for or relative_segment_path
        self._writer = None
        self._temp_path: Optional[Path] = None
        self._start_ts: Optional[float] = None
        self._last_ts: Optional[float] = None
        self._frames = 0
        self._width = 0
        self._height = 0
        self._existing: Set[str] = set()

    @property
    def active(self) -> bool:
        return self._writer is not None

    def _open(self, frame, now: float) -> None:
        height, width = frame.shape[:2]
        if width <= 0 or height <= 0:
            raise ValueError("cannot record an empty frame")
        private_dir(self.cache_root)
        self._temp_path = self.cache_root / (
            "%s-%s.mp4" % (_safe_camera_id(self.camera_id), uuid.uuid4().hex)
        )
        writer = cv2.VideoWriter(
            str(self._temp_path),
            cv2.VideoWriter_fourcc(*"mp4v"),
            self.fps,
            (int(width), int(height)),
        )
        if not writer.isOpened():
            writer.release()
            try:
                self._temp_path.unlink()
            except OSError:
                pass
            self._temp_path = None
            raise OSError("OpenCV could not open a video writer for recording")
        self._writer = writer
        self._start_ts = float(now)
        self._last_ts = float(now)
        self._frames = 0
        self._width = int(width)
        self._height = int(height)

    def write(self, frame, now: float) -> List[SegmentInfo]:
        if frame is None or getattr(frame, "size", 0) == 0:
            return []
        finished: List[SegmentInfo] = []
        now = float(now)
        if self._writer is None:
            self._open(frame, now)
        elif now - float(self._start_ts or now) >= self.segment_s:
            info = self._finish(now)
            if info is not None:
                finished.append(info)
            self._open(frame, now)
        self._writer.write(frame)
        self._frames += 1
        self._last_ts = now
        return finished

    def _finish(self, now: float) -> Optional[SegmentInfo]:
        writer = self._writer
        temp = self._temp_path
        start = self._start_ts
        frames = self._frames
        width, height = self._width, self._height
        self._writer = None
        self._temp_path = None
        self._start_ts = None
        self._last_ts = None
        self._frames = 0
        if writer is None or temp is None:
            return None
        try:
            writer.release()
        except Exception:
            pass
        if frames <= 0 or not temp.exists():
            try:
                temp.unlink()
            except OSError:
                pass
            return None
        assert start is not None
        end = max(float(start), float(now))
        relative = self.filename_for(self.camera_id, start, self._existing)
        final_path = self.recordings_root / Path(relative)
        private_dir(final_path.parent)
        try:
            size = temp.stat().st_size
            os.replace(str(temp), str(final_path))
            private_file(final_path, 0o600)
        except OSError:
            try:
                temp.unlink()
            except OSError:
                pass
            raise
        self._existing.add(relative)
        info = SegmentInfo(
            camera_id=self.camera_id,
            path=Path(relative).as_posix(),
            abs_path=str(final_path),
            start_ts=float(start),
            end_ts=end,
            size_bytes=int(size),
            codec="mp4v",
            width=width,
            height=height,
            mode="opencv_reencode",
        )
        if self.on_segment is not None:
            self.on_segment(info)
        return info

    def close(self, now: Optional[float] = None) -> List[SegmentInfo]:
        if self._writer is None:
            return []
        info = self._finish(
            float(now) if now is not None else float(self._last_ts or time.time())
        )
        return [info] if info is not None else []


@dataclass(frozen=True)
class SegmentDecision:
    keep: bool
    has_motion: bool = False
    has_event: bool = False


class ActivityWindow:
    """Thread-safe event horizon used to gate stream-copy segments.

    Each event keeps segments overlapping ``[event_start - pre_capture_s,
    event_end + post_capture_s]``. This covers split segments at a 10 s
    boundary because both adjacent segments intersect the expanded window.
    """

    def __init__(
        self,
        pre_capture_s: float = 5.0,
        post_capture_s: float = 10.0,
        *,
        max_events: int = 4096,
    ) -> None:
        self._lock = threading.Lock()
        self._pre_capture_s = max(0.0, float(pre_capture_s))
        self._post_capture_s = max(0.0, float(post_capture_s))
        self._settings: Dict[str, tuple] = {}
        self._events: Dict[str, List[tuple]] = {}
        self._max_events = max(16, int(max_events))

    def configure(self, camera_id: str, pre_capture_s: float, post_capture_s: float) -> None:
        with self._lock:
            self._settings[str(camera_id)] = (
                max(0.0, float(pre_capture_s)),
                max(0.0, float(post_capture_s)),
            )

    def limits(self, camera_id: str) -> tuple:
        with self._lock:
            return self._settings.get(
                str(camera_id), (self._pre_capture_s, self._post_capture_s)
            )

    def record(
        self,
        camera_id: str,
        kind: str,
        ts_start: float,
        ts_end: Optional[float] = None,
    ) -> None:
        start = float(ts_start)
        end = max(start, float(ts_end)) if ts_end is not None else start
        normalized = "motion" if str(kind) == "motion" else "event"
        key = str(camera_id)
        with self._lock:
            events = self._events.setdefault(key, [])
            events.append((normalized, start, end))
            if len(events) > self._max_events:
                del events[: len(events) - self._max_events]

    def evaluate(self, camera_id: str, start_ts: float, end_ts: float) -> SegmentDecision:
        start = float(start_ts)
        end = max(start, float(end_ts))
        key = str(camera_id)
        with self._lock:
            pre, post = self._settings.get(
                key, (self._pre_capture_s, self._post_capture_s)
            )
            events = list(self._events.get(key, ()))
        has_motion = False
        has_event = False
        for kind, ev_start, ev_end in events:
            window_start = ev_start - pre
            window_end = ev_end + post
            if end >= window_start and start <= window_end:
                if kind == "motion":
                    has_motion = True
                else:
                    has_event = True
        return SegmentDecision(has_motion or has_event, has_motion, has_event)

    def should_keep(self, camera_id: str, start_ts: float, end_ts: float) -> bool:
        return self.evaluate(camera_id, start_ts, end_ts).keep

    def recent(self, camera_id: str, now: float, window_s: Optional[float] = None) -> bool:
        """True when an event horizon currently covers ``now`` (fallback gate)."""
        key = str(camera_id)
        with self._lock:
            pre, post = self._settings.get(
                key, (self._pre_capture_s, self._post_capture_s)
            )
            events = list(self._events.get(key, ()))
        if window_s is not None:
            post = max(post, float(window_s))
        for _kind, ev_start, ev_end in events:
            if ev_start - pre <= now <= ev_end + post:
                return True
        return False

    def clear(self, camera_id: Optional[str] = None) -> None:
        with self._lock:
            if camera_id is None:
                self._events.clear()
            else:
                self._events.pop(str(camera_id), None)


class CameraRecorder(threading.Thread):
    def __init__(
        self,
        config: VigilConfig,
        camera: CameraConfig,
        record_config: RecordConfig,
        recordings_root: Path,
        cache_root: Path,
        *,
        ffmpeg_bin: Optional[str] = None,
        on_segment: Optional[Callable[[SegmentInfo], None]] = None,
        capture_factory: Optional[Callable[[str], object]] = None,
        clock: Callable[[], float] = time.time,
        backoff_s: float = 0.5,
        gate: Optional[Callable[[], bool]] = None,
        segment_gate: Optional[Callable[[str, float, float], object]] = None,
    ) -> None:
        super().__init__(
            name="vigil-record-%s" % camera.id, daemon=True
        )
        self.config = config
        self.camera = camera
        self.record_config = record_config
        self.recordings_root = Path(recordings_root)
        self.cache_root = Path(cache_root)
        configured_bin = str(ffmpeg_bin or "").strip() or str(record_config.ffmpeg_bin or "").strip()
        self._ffmpeg_bin = configured_bin or None
        self._on_segment = on_segment
        self._capture_factory = capture_factory
        self._clock = clock
        self._gate = gate
        self._segment_gate = segment_gate
        self._gate_post_s = max(0.0, float(record_config.post_capture_s))
        self._backoff_s = max(0.05, float(backoff_s))
        self._stop_event = threading.Event()
        self.backend = backend_status(record_config, record_config, self._ffmpeg_bin)
        self._state_lock = threading.Lock()
        self._state = "idle"
        self._reason = ""
        self.frames = 0
        self.segments = 0
        self.errors = 0
        self._started_at = 0.0
        self._writer_lock = threading.Lock()
        self._stop_timeout = 2.0

    def stats(self) -> dict:
        with self._state_lock:
            return {
                "camera_id": self.camera.id,
                "state": self._state,
                "reason": self._reason,
                "backend": self.backend.mode,
                "available": self.backend.available,
                "frames": self.frames,
                "segments": self.segments,
                "errors": self.errors,
                "started_at": self._started_at,
            }

    def _set_state(self, state: str, reason: str = "") -> None:
        with self._state_lock:
            self._state = state
            self._reason = reason

    def _segment_decision(self, start_ts: float, end_ts: float) -> SegmentDecision:
        if self._segment_gate is None:
            return SegmentDecision(True)
        try:
            result = self._segment_gate(self.camera.id, float(start_ts), float(end_ts))
        except Exception:
            log.exception(
                "recording segment gate failed; keeping segment",
                extra={"event": "record.gate_failed", "camera_id": self.camera.id},
            )
            return SegmentDecision(True)
        if isinstance(result, SegmentDecision):
            return result
        if isinstance(result, bool):
            return SegmentDecision(result)
        try:
            keep, has_motion, has_event = result
            return SegmentDecision(bool(keep), bool(has_motion), bool(has_event))
        except Exception:
            return SegmentDecision(bool(result))

    def request_stop(self) -> None:
        self._stop_event.set()

    def stop(self, timeout: float = 5.0) -> None:
        self._stop_event.set()
        self._stop_timeout = max(0.1, float(timeout))
        if self.is_alive() and threading.current_thread() is not self:
            self.join(timeout)

    def _commit(self, info: SegmentInfo) -> None:
        with self._state_lock:
            self.segments += 1
        if self._on_segment is not None:
            try:
                self._on_segment(info)
            except Exception:
                with self._state_lock:
                    self.errors += 1
                log.exception(
                    "recording segment commit failed",
                    extra={"event": "record.commit_failed", "camera_id": self.camera.id},
                )

    def run(self) -> None:
        self._started_at = float(self._clock())
        if not self.backend.available:
            self._set_state("unavailable", self.backend.reason)
            return
        while not self._stop_event.is_set():
            try:
                if self.backend.mode == "ffmpeg_copy" and ffmpeg_path(self._ffmpeg_bin):
                    self._run_ffmpeg()
                elif self.backend.mode == "pyav_copy" and pyav_available():
                    self._run_pyav()
                elif self.backend.mode == "opencv_reencode":
                    self._run_opencv()
                else:
                    self._set_state("unavailable", self.backend.reason)
                    return
            except Exception as err:
                with self._state_lock:
                    self.errors += 1
                self._set_state("error", redact_text(str(err)))
                log.exception(
                    "recording worker failed",
                    extra={"event": "record.failed", "camera_id": self.camera.id},
                )
            if self._stop_event.wait(self._backoff_s):
                break
        if self._state not in ("unavailable", "error"):
            self._set_state("stopped")

    def _open_capture(self, target: str):
        if self._capture_factory is not None:
            return self._capture_factory(target)
        capture = cv2.VideoCapture(target)
        if target.lower().startswith(("rtsp://", "rtsps://")):
            try:
                capture.set(
                    cv2.CAP_PROP_OPEN_TIMEOUT_MSEC,
                    int(self.config.capture.open_timeout_ms),
                )
            except Exception:
                pass
        return capture

    def _run_opencv(self) -> None:
        target = _target_from_camera(self.config, self.camera)
        capture = self._open_capture(target)
        opened = capture.isOpened() if hasattr(capture, "isOpened") else True
        if not opened:
            try:
                capture.release()
            except Exception:
                pass
            self._set_state("backoff", "could not open recording source")
            with self._state_lock:
                self.errors += 1
            self._stop_event.wait(self._backoff_s)
            return
        fps = 25.0
        try:
            fps = float(capture.get(cv2.CAP_PROP_FPS) or 0.0)
            if fps <= 1.0 or fps > 120.0:
                fps = 25.0
        except Exception:
            pass
        writer = OpenCVSegmentWriter(
            camera_id=self.camera.id,
            recordings_root=self.recordings_root,
            cache_root=self.cache_root,
            segment_s=self.record_config.segment_s,
            fps=fps,
            on_segment=self._commit,
        )
        self._set_state("recording")
        last_wall = time.monotonic()
        next_frame_at = last_wall
        is_file = Path(target).suffix.lower() in VIDEO_SUFFIXES
        try:
            while not self._stop_event.is_set():
                ok, frame = capture.read()
                if not ok or frame is None:
                    break
                now = float(self._clock())
                if self._gate is not None and not self._gate():
                    if writer.active:
                        writer.close(now=now)
                    continue
                writer.write(frame, now)
                with self._state_lock:
                    self.frames += 1
                if is_file:
                    next_frame_at += 1.0 / fps
                    delay = next_frame_at - time.monotonic()
                    if delay > 0:
                        self._stop_event.wait(min(delay, 0.25))
                    elif delay < -1.0:
                        next_frame_at = time.monotonic()
        finally:
            try:
                capture.release()
            except Exception:
                pass
            writer.close(now=float(self._clock()))
        if not self._stop_event.is_set():
            self._set_state("reconnecting")

    def _run_ffmpeg(self) -> None:
        binary = ffmpeg_path(self._ffmpeg_bin)
        if not binary:
            self._set_state("unavailable", "ffmpeg executable not found")
            return
        target = _target_from_camera(self.config, self.camera)
        private_dir(self.cache_root)
        private_dir(self.recordings_root)
        pattern = str(
            self.cache_root
            / ("%s-%%Y%%m%%d-%%H%%M%%S.mp4" % _safe_camera_id(self.camera.id))
        )
        command = [
            binary,
            "-hide_banner",
            "-loglevel",
            "error",
            "-nostdin",
        ]
        if target.lower().startswith(("rtsp://", "rtsps://")):
            command.extend(["-rtsp_transport", self.record_config.rtsp_transport])
        if not target.lower().startswith(
            ("rtsp://", "rtsps://", "http://", "https://", "udp://", "tcp://")
        ):
            # Pace local files to real time so a recorded video-file camera
            # produces wall-clock segments instead of racing to EOF.
            command.append("-re")
        command.extend(["-i", target, "-map", "0:v:0"])
        if self.record_config.audio:
            command.extend(["-map", "0:a:0?"])
        else:
            command.append("-an")
        command.extend(
            [
                "-c",
                "copy",
                "-f",
                "segment",
                "-segment_time",
                str(self.record_config.segment_s),
                "-reset_timestamps",
                "1",
                "-strftime",
                "1",
                pattern,
            ]
        )
        self._set_state("recording")
        process = subprocess.Popen(
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            while process.poll() is None and not self._stop_event.is_set():
                self._finalize_ffmpeg_cache(pattern)
                self._stop_event.wait(0.2)
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=min(1.0, max(0.2, self._stop_timeout)))
                except Exception:
                    try:
                        process.kill()
                    except Exception:
                        pass
                    try:
                        process.wait(timeout=2.0)
                    except Exception:
                        pass
            self._finalize_ffmpeg_cache(pattern, force=True)
        if process.returncode not in (0, None) and not self._stop_event.is_set():
            self._set_state("error", "ffmpeg exited with code %s" % process.returncode)
            with self._state_lock:
                self.errors += 1

    def _finalize_ffmpeg_cache(self, pattern: str, force: bool = False) -> None:
        cache = Path(self.cache_root)
        if not cache.is_dir():
            return
        prefix = _safe_camera_id(self.camera.id) + "-"
        files = sorted(
            path for path in cache.glob(prefix + "*.mp4") if path.is_file()
        )
        if not files:
            return
        wall_now = time.time()
        clock_now = float(self._clock())
        for index, path in enumerate(files):
            is_latest = index == len(files) - 1
            if is_latest and not force:
                try:
                    if wall_now - path.stat().st_mtime < 1.0:
                        continue
                except OSError:
                    continue
            try:
                stamp_text = path.stem[len(prefix) :]
                start = time.mktime(
                    time.strptime(stamp_text, "%Y%m%d-%H%M%S")
                )
            except Exception:
                try:
                    start = path.stat().st_mtime
                except OSError:
                    continue
            try:
                stat = path.stat()
                size = stat.st_size
                mtime = stat.st_mtime
            except OSError:
                continue
            end = max(
                start + max(1.0, float(self.record_config.segment_s)),
                float(mtime),
            )
            has_motion = False
            has_event = False
            if self._segment_gate is not None:
                # Hold finalized stream-copy segments in cache through the
                # post-capture horizon so an event arriving just after a
                # segment boundary can retain both adjacent segments.
                if not force and clock_now < end + self._gate_post_s:
                    continue
                decision = self._segment_decision(start, end)
                if not decision.keep:
                    try:
                        path.unlink()
                    except OSError:
                        log.exception("could not discard idle gated segment")
                    continue
                has_motion = decision.has_motion
                has_event = decision.has_event
            relative = relative_segment_path(
                self.camera.id, start, existing=set()
            )
            final_path = self.recordings_root / Path(relative)
            private_dir(final_path.parent)
            try:
                if final_path.exists():
                    relative = relative_segment_path(
                        self.camera.id, start, existing={relative}
                    )
                    final_path = self.recordings_root / Path(relative)
                os.replace(str(path), str(final_path))
                private_file(final_path, 0o600)
            except PermissionError:
                # The ffmpeg segment muxer still holds the active file open.
                # Retry on the next poll (or after process termination).
                if force:
                    log.warning(
                        "could not finalize active ffmpeg segment",
                        extra={"event": "recording.finalize_busy"},
                    )
                continue
            except OSError:
                log.exception("could not finalize ffmpeg segment")
                continue
            self._commit(
                SegmentInfo(
                    camera_id=self.camera.id,
                    path=Path(relative).as_posix(),
                    abs_path=str(final_path),
                    start_ts=float(start),
                    end_ts=float(end),
                    size_bytes=int(size),
                    codec="copy",
                    mode="ffmpeg_copy",
                    has_motion=has_motion,
                    has_event=has_event,
                )
            )

    def _run_pyav(self) -> None:
        import av

        target = _target_from_camera(self.config, self.camera)
        private_dir(self.cache_root)
        self._set_state("recording")
        container = av.open(
            target,
            options=(
                {"rtsp_transport": self.record_config.rtsp_transport}
                if target.lower().startswith(("rtsp://", "rtsps://"))
                else {}
            ),
        )
        try:
            if not container.streams.video:
                raise RuntimeError("no video stream in recording source")
            video_in = container.streams.video[0]
            audio_in = (
                container.streams.audio[0]
                if self.record_config.audio and container.streams.audio
                else None
            )
            output = None
            temp = None
            start = float(self._clock())
            video_out = None
            audio_out = None
            streams = {}
            pending: List[tuple] = []

            def publish_segment(
                temp_path: Path,
                seg_start: float,
                seg_end: float,
                size: int,
                decision: SegmentDecision,
            ) -> None:
                relative = relative_segment_path(
                    self.camera.id, seg_start, existing=set()
                )
                final_path = self.recordings_root / Path(relative)
                private_dir(final_path.parent)
                try:
                    if final_path.exists():
                        relative = relative_segment_path(
                            self.camera.id,
                            seg_start,
                            existing={relative},
                        )
                        final_path = self.recordings_root / Path(relative)
                    os.replace(str(temp_path), str(final_path))
                    private_file(final_path, 0o600)
                except OSError:
                    log.exception("could not finalize pyav segment")
                    return
                self._commit(
                    SegmentInfo(
                        camera_id=self.camera.id,
                        path=Path(relative).as_posix(),
                        abs_path=str(final_path),
                        start_ts=float(seg_start),
                        end_ts=float(seg_end),
                        size_bytes=int(size),
                        codec="copy",
                        mode="pyav_copy",
                        has_motion=bool(decision.has_motion),
                        has_event=bool(decision.has_event),
                    )
                )

            def decide_pending(force: bool = False) -> None:
                now = float(self._clock())
                for item in list(pending):
                    temp_path, seg_start, seg_end, size = item
                    if not force and now < seg_end + self._gate_post_s:
                        continue
                    pending.remove(item)
                    if not temp_path.exists():
                        continue
                    decision = self._segment_decision(seg_start, seg_end)
                    if decision.keep:
                        publish_segment(
                            temp_path, seg_start, seg_end, size, decision
                        )
                    else:
                        try:
                            temp_path.unlink()
                        except OSError:
                            log.exception("could not discard idle pyav segment")

            def open_segment():
                nonlocal output, temp, start, video_out, audio_out, streams
                temp = self.cache_root / (
                    "%s-%s.mp4" % (_safe_camera_id(self.camera.id), uuid.uuid4().hex)
                )
                output = av.open(str(temp), mode="w")
                video_out = output.add_stream_from_template(video_in)
                streams[video_in] = video_out
                if audio_in is not None:
                    audio_out = output.add_stream_from_template(audio_in)
                    streams[audio_in] = audio_out
                start = float(self._clock())

            def close_segment(force: bool = False):
                nonlocal output, temp
                if output is None or temp is None:
                    return
                seg_temp = temp
                seg_start = start
                seg_end = float(self._clock())
                try:
                    output.close()
                finally:
                    output = None
                    temp = None
                if not seg_temp.exists():
                    return
                try:
                    size = seg_temp.stat().st_size
                except OSError:
                    return
                if self._segment_gate is None:
                    publish_segment(
                        seg_temp, seg_start, seg_end, size, SegmentDecision(True)
                    )
                elif force or float(self._clock()) >= seg_end + self._gate_post_s:
                    decision = self._segment_decision(seg_start, seg_end)
                    if decision.keep:
                        publish_segment(
                            seg_temp, seg_start, seg_end, size, decision
                        )
                    else:
                        try:
                            seg_temp.unlink()
                        except OSError:
                            log.exception("could not discard idle pyav segment")
                else:
                    pending.append((seg_temp, seg_start, seg_end, size))

            open_segment()
            is_file = Path(target).suffix.lower() in VIDEO_SUFFIXES
            pace_origin_pts = None
            pace_origin_wall = None
            try:
                for packet in container.demux(video_in, *([audio_in] if audio_in else [])):
                    if self._stop_event.is_set():
                        break
                    if packet.dts is None:
                        continue
                    if is_file and packet.pts is not None:
                        try:
                            pts_seconds = float(packet.pts) * float(
                                video_in.time_base
                            )
                        except Exception:
                            pts_seconds = None
                        if pts_seconds is not None:
                            if pace_origin_pts is None:
                                pace_origin_pts = pts_seconds
                                pace_origin_wall = time.monotonic()
                            else:
                                delay = (
                                    pace_origin_wall
                                    + (pts_seconds - pace_origin_pts)
                                    - time.monotonic()
                                )
                                if delay > 0 and self._stop_event.wait(min(delay, 0.5)):
                                    break
                    if float(self._clock()) - start >= self.record_config.segment_s:
                        close_segment()
                        open_segment()
                    out_stream = streams.get(packet.stream)
                    if out_stream is None:
                        continue
                    packet.stream = out_stream
                    output.mux(packet)
                    if pending:
                        decide_pending()
            finally:
                close_segment(force=True)
                decide_pending(force=True)
        finally:
            container.close()
        if not self._stop_event.is_set():
            self._set_state("reconnecting")


class RecordingManager:
    def __init__(
        self,
        config: VigilConfig,
        data_path: Path,
        *,
        store: Optional[RecordingStore] = None,
        recorder_factory: Optional[Callable[..., CameraRecorder]] = None,
        ffmpeg_bin: Optional[str] = None,
        bus=None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.config = config
        self.data_path = Path(data_path)
        self._bus = bus
        self._clock = clock
        self._queue = None
        self._activity_needed = False
        self._activity_lock = threading.Lock()
        self._activity = {}
        self._camera_modes: Dict[str, str] = {}
        self.activity_window = ActivityWindow(
            pre_capture_s=float(config.record.pre_capture_s),
            post_capture_s=float(config.record.post_capture_s),
        )
        self._own_engine = None
        if store is None:
            self._own_engine = create_schema(
                make_engine(db_path(config, self.data_path))
            )
            store = RecordingStore(self._own_engine)
        self.store = store
        self._recorder_factory = recorder_factory
        self._ffmpeg_bin = ffmpeg_bin
        self._recorders: List[CameraRecorder] = []
        self._running = False
        self._build()

    def _effective_ffmpeg_bin(self, record_config: Optional[RecordConfig] = None) -> Optional[str]:
        explicit = str(self._ffmpeg_bin or "").strip()
        if explicit:
            return explicit
        if record_config is not None:
            configured = str(record_config.ffmpeg_bin or "").strip()
            if configured:
                return configured
        configured = str(self.config.record.ffmpeg_bin or "").strip()
        return configured or None

    def _sync_activity_subscription(self, active: bool) -> None:
        if self._bus is None:
            return
        if active and self._queue is None:
            self._queue = self._bus.subscribe(1024)
        elif not active and self._queue is not None:
            self._bus.unsubscribe(self._queue)
            self._queue = None
            with self._activity_lock:
                self._activity.clear()
            self.activity_window.clear()

    @property
    def recordings_root(self) -> Path:
        return recordings_dir(self.config, self.data_path)

    @property
    def cache_root(self) -> Path:
        return cache_dir(self.config, self.data_path)

    def _drain_activity(self) -> None:
        if self._queue is None:
            return
        while True:
            try:
                record = self._queue.get(timeout=0)
            except Exception:
                break
            if record is None:
                break
            camera_id = getattr(record, "camera_id", None)
            event_type = str(getattr(record, "type", "") or "")
            raw_start = getattr(record, "ts_start", None)
            raw_end = getattr(record, "ts_end", None)
            if raw_start is None:
                raw_start = raw_end
            if not camera_id or raw_start is None:
                continue
            ts_start = float(raw_start)
            ts_end = max(ts_start, float(raw_end)) if raw_end is not None else ts_start
            kind = "motion" if event_type == "motion" else "event"
            self.activity_window.record(camera_id, kind, ts_start, ts_end)
            with self._activity_lock:
                self._activity[(camera_id, kind)] = max(
                    ts_end, float(self._activity.get((camera_id, kind), 0.0))
                )
            # Retroactively flag rows already committed before the event was
            # observed (for example an event slightly after a boundary).
            mark_flags = getattr(self.store, "mark_flags", None)
            if callable(mark_flags):
                pre, post = self.activity_window.limits(camera_id)
                try:
                    if kind == "motion":
                        mark_flags(
                            camera_id,
                            ts_start - pre,
                            ts_end + post,
                            has_motion=True,
                        )
                    else:
                        mark_flags(
                            camera_id,
                            ts_start - pre,
                            ts_end + post,
                            has_event=True,
                        )
                except Exception:
                    log.exception(
                        "could not mark overlapping recording segments",
                        extra={"event": "record.mark_failed", "camera_id": camera_id},
                    )

    def segment_gate(self, camera_id: str, start_ts: float, end_ts: float) -> SegmentDecision:
        self._drain_activity()
        return self.activity_window.evaluate(camera_id, start_ts, end_ts)

    def _should_record(self, camera_id: str, mode: str) -> bool:
        if mode in ("continuous", "", None):
            return True
        if mode == "off":
            return False
        self._drain_activity()
        now = float(self._clock())
        window = 10.0
        try:
            camera = self.config.camera(camera_id)
            window = max(window, float(self.config.record_for(camera).post_capture_s))
        except Exception:
            pass
        return self.activity_window.recent(camera_id, now, window_s=window)

    def _build(self) -> None:
        self._recorders = []
        self._camera_modes = {}
        needs_activity = False
        factory = self._recorder_factory or CameraRecorder
        for camera in self.config.cameras:
            if not camera.enabled:
                continue
            record_config = self.config.record_for(camera)
            self._camera_modes[camera.id] = record_config.mode
            self.activity_window.configure(
                camera.id,
                record_config.pre_capture_s,
                record_config.post_capture_s,
            )
            ffmpeg_bin = self._effective_ffmpeg_bin(record_config)
            status = backend_status(record_config, record_config, ffmpeg_bin)
            if not status.available:
                continue
            gate = None
            segment_gate = None
            if record_config.mode in ("motion", "event"):
                needs_activity = True
                if status.mode in ("ffmpeg_copy", "pyav_copy"):
                    # Stream-copy workers always record to cache and the
                    # manager decides after the post-capture horizon; never
                    # force an OpenCV H.264 re-encode for gating.
                    segment_gate = self.segment_gate
                else:
                    gate = lambda cid=camera.id, mode=record_config.mode: self._should_record(cid, mode)
                    log.warning(
                        "camera %s uses OpenCV %s fallback for %s recording; "
                        "browser playback may be unavailable",
                        camera.id,
                        status.mode,
                        record_config.mode,
                        extra={"event": "record.fallback", "camera_id": camera.id},
                    )
            kwargs = {
                "ffmpeg_bin": ffmpeg_bin,
                "on_segment": self._on_segment,
                "gate": gate,
                "clock": self._clock,
            }
            if segment_gate is not None:
                kwargs["segment_gate"] = segment_gate
            try:
                recorder = factory(
                    self.config,
                    camera,
                    record_config,
                    self.recordings_root,
                    self.cache_root,
                    **kwargs,
                )
            except TypeError as err:
                if segment_gate is not None and "segment_gate" in str(err):
                    kwargs.pop("segment_gate", None)
                    recorder = factory(
                        self.config,
                        camera,
                        record_config,
                        self.recordings_root,
                        self.cache_root,
                        **kwargs,
                    )
                else:
                    raise
            self._recorders.append(recorder)
        self._activity_needed = needs_activity
        self._sync_activity_subscription(needs_activity)

    def _on_segment(self, info: SegmentInfo) -> None:
        self.store.add(
            info.camera_id,
            info.path,
            info.start_ts,
            info.end_ts,
            size_bytes=info.size_bytes,
            codec=info.codec,
            width=info.width,
            height=info.height,
            has_audio=info.has_audio,
            has_motion=info.has_motion,
            has_event=info.has_event,
            state="ready",
        )

    @property
    def camera_ids(self) -> List[str]:
        return [recorder.camera.id for recorder in self._recorders]

    def start(self) -> "RecordingManager":
        self._running = True
        self._sync_activity_subscription(self._activity_needed)
        for recorder in list(self._recorders):
            if not recorder.is_alive() and recorder.ident is None:
                try:
                    recorder.start()
                except Exception:
                    log.exception(
                        "recording worker failed to start",
                        extra={"event": "record.start_failed"},
                    )
        return self

    def stop(self, timeout: float = 5.0) -> None:
        self._running = False
        self._sync_activity_subscription(False)
        if not self._recorders:
            return
        deadline = time.monotonic() + max(0.1, float(timeout))
        for recorder in self._recorders:
            try:
                recorder.request_stop()
            except Exception:
                log.exception("recording worker stop request failed")
        for recorder in self._recorders:
            try:
                remaining = max(0.05, deadline - time.monotonic())
                recorder.stop(remaining)
            except Exception:
                log.exception("recording worker stop failed")

    def reconfigure(self, config: VigilConfig) -> None:
        was_running = self._running
        self.stop()
        self.config = config
        self._build()
        if was_running:
            self.start()

    def stats(self) -> List[dict]:
        return [recorder.stats() for recorder in self._recorders]

    def status(self) -> dict:
        config = self.config.record
        status = backend_status(
            config, config, self._effective_ffmpeg_bin(config)
        )
        return {
            "mode": status.mode,
            "available": status.available,
            "reason": status.reason,
            "root": str(self.recordings_root),
            "cache": str(self.cache_root),
            "cameras": self.stats(),
            "segments": self.store.count(),
            "bytes": self.store.total_bytes(),
        }
