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


def ffmpeg_path(explicit: Optional[str] = None) -> Optional[str]:
    if explicit is not None:
        return str(explicit) if str(explicit).strip() else None
    configured = os.environ.get("VIGIL_FFMPEG", "").strip()
    if configured:
        candidate = Path(configured)
        return str(candidate) if candidate.is_file() else None
    return shutil.which("ffmpeg")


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
        if ffmpeg_path(ffmpeg_bin):
            return BackendStatus(
                "ffmpeg_copy", True, "system FFmpeg stream copy is available"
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
    ) -> None:
        super().__init__(
            name="vigil-record-%s" % camera.id, daemon=True
        )
        self.config = config
        self.camera = camera
        self.record_config = record_config
        self.recordings_root = Path(recordings_root)
        self.cache_root = Path(cache_root)
        self._ffmpeg_bin = ffmpeg_bin
        self._on_segment = on_segment
        self._capture_factory = capture_factory
        self._clock = clock
        self._gate = gate
        self._backoff_s = max(0.05, float(backoff_s))
        self._stop_event = threading.Event()
        self.backend = backend_status(record_config, record_config, ffmpeg_bin)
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
        now = time.time()
        for index, path in enumerate(files):
            is_latest = index == len(files) - 1
            if is_latest and not force:
                try:
                    if now - path.stat().st_mtime < 1.0:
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

            def close_segment():
                nonlocal output, temp
                if output is None or temp is None:
                    return
                try:
                    output.close()
                finally:
                    output = None
                    if temp.exists():
                        relative = relative_segment_path(
                            self.camera.id, start, existing=set()
                        )
                        final_path = self.recordings_root / Path(relative)
                        private_dir(final_path.parent)
                        try:
                            size = temp.stat().st_size
                            os.replace(str(temp), str(final_path))
                            private_file(final_path, 0o600)
                        except OSError:
                            log.exception("could not finalize pyav segment")
                        else:
                            self._commit(
                                SegmentInfo(
                                    camera_id=self.camera.id,
                                    path=Path(relative).as_posix(),
                                    abs_path=str(final_path),
                                    start_ts=start,
                                    end_ts=float(self._clock()),
                                    size_bytes=int(size),
                                    codec="copy",
                                    mode="pyav_copy",
                                )
                            )
                    temp = None

            open_segment()
            try:
                for packet in container.demux(video_in, *([audio_in] if audio_in else [])):
                    if self._stop_event.is_set():
                        break
                    if packet.dts is None:
                        continue
                    if float(self._clock()) - start >= self.record_config.segment_s:
                        close_segment()
                        open_segment()
                    out_stream = streams.get(packet.stream)
                    if out_stream is None:
                        continue
                    packet.stream = out_stream
                    output.mux(packet)
            finally:
                close_segment()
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
    ) -> None:
        self.config = config
        self.data_path = Path(data_path)
        self._bus = bus
        self._queue = None
        self._activity_needed = False
        self._activity_lock = threading.Lock()
        self._activity = {}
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
            record = self._queue.get(timeout=0)
            if record is None:
                break
            camera_id = getattr(record, "camera_id", None)
            event_type = str(getattr(record, "type", "") or "")
            ts = getattr(record, "ts_end", None) or getattr(record, "ts_start", None)
            if not camera_id or ts is None:
                continue
            with self._activity_lock:
                self._activity[(camera_id, "motion" if event_type == "motion" else "event")] = max(
                    float(ts), float(self._activity.get((camera_id, "motion" if event_type == "motion" else "event"), 0.0))
                )

    def _should_record(self, camera_id: str, mode: str) -> bool:
        if mode in ("continuous", "", None):
            return True
        if mode == "off":
            return False
        self._drain_activity()
        now = time.time()
        window = 10.0
        with self._activity_lock:
            motion_ts = self._activity.get((camera_id, "motion"), 0.0)
            event_ts = self._activity.get((camera_id, "event"), 0.0)
        if mode == "motion":
            return now - motion_ts <= window
        if mode == "event":
            return now - event_ts <= window
        return True

    def _build(self) -> None:
        self._recorders = []
        needs_activity = False
        factory = self._recorder_factory or CameraRecorder
        for camera in self.config.cameras:
            if not camera.enabled:
                continue
            record_config = self.config.record_for(camera)
            effective = record_config
            if record_config.mode in ("motion", "event"):
                # Gate-capable recording uses the frame writer so motion/event
                # modes do not record continuously; stream copy stays for
                # continuous mode.
                effective = record_config.model_copy(update={"codec": "h264"})
            status = backend_status(effective, effective, self._ffmpeg_bin)
            if not status.available:
                continue
            gate = None
            if effective.mode in ("motion", "event"):
                needs_activity = True
                gate = lambda cid=camera.id, mode=effective.mode: self._should_record(cid, mode)
            self._recorders.append(
                factory(
                    self.config,
                    camera,
                    effective,
                    self.recordings_root,
                    self.cache_root,
                    ffmpeg_bin=self._ffmpeg_bin,
                    on_segment=self._on_segment,
                    gate=gate,
                )
            )
        self._activity_needed = needs_activity
        self._sync_activity_subscription(needs_activity and self._running)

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
        status = backend_status(config, config, self._ffmpeg_bin)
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
