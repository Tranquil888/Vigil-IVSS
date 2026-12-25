"""One capture thread per camera. It never waits for inference."""

from __future__ import annotations

import logging
import math
import threading
import time
from collections import deque
from typing import Callable, Optional

import cv2
import numpy as np

from ..config.models import CameraConfig, CaptureConfig, InferenceConfig, MotionConfig
from ..core.records import EventRecord, EventType, Frame
from ..core.queues import DropOldestQueue, LatestFrame
from .source import FrameSource, OpenCVSource
from .state import BackoffPolicy, CameraState, OfflineTracker

log = logging.getLogger(__name__)

MAX_FRAME_SIDE = 3840
MAX_FRAME_PIXELS = 8_000_000
PREROLL_MAX_FRAMES = 10


def _bounded_frame(image: Optional[np.ndarray]) -> Optional[np.ndarray]:
    """Downscale unusually large frames before they enter worker queues."""
    if image is None or getattr(image, "size", 0) == 0:
        return None
    height, width = image.shape[:2]
    if height <= 0 or width <= 0:
        return None
    scale = 1.0
    longest = max(width, height)
    if longest > MAX_FRAME_SIDE:
        scale = min(scale, MAX_FRAME_SIDE / float(longest))
    pixels = width * height
    if pixels > MAX_FRAME_PIXELS:
        scale = min(scale, math.sqrt(MAX_FRAME_PIXELS / float(pixels)))
    if scale >= 1.0:
        return image
    target = (
        max(1, int(round(width * scale))),
        max(1, int(round(height * scale))),
    )
    return cv2.resize(image, target, interpolation=cv2.INTER_AREA)


class PrerollBuffer:
    """Bounded frames from before the motion gate opens, for snapshots."""

    def __init__(
        self,
        seconds: float,
        analysis_fps: float,
        max_frames: int = PREROLL_MAX_FRAMES,
    ) -> None:
        self.seconds = max(0.0, float(seconds))
        self._cap_frames = max(1, int(max_frames))
        self.max_frames = self._cap_frames
        if self.seconds > 0:
            computed = max(
                1, int(math.ceil(self.seconds * max(1.0, float(analysis_fps))))
            )
            self.max_frames = min(self._cap_frames, computed)
        self._frames = deque()

    def clear(self) -> None:
        self._frames.clear()

    def configure_rate(self, analysis_fps: float) -> None:
        if self.seconds > 0:
            computed = max(
                1, int(math.ceil(self.seconds * max(1.0, float(analysis_fps))))
            )
            self.max_frames = min(self._cap_frames, computed)
            while len(self._frames) > self.max_frames:
                self._frames.popleft()

    def prune(self, now: float) -> None:
        cutoff = float(now) - self.seconds
        while self._frames and self._frames[0].captured_at < cutoff:
            self._frames.popleft()

    def add(self, frame: Frame, now: float) -> None:
        if self.seconds <= 0.0:
            return
        self.prune(now)
        if frame.image is None:
            return
        self._frames.append(frame)
        while len(self._frames) > self.max_frames:
            self._frames.popleft()

    def take(
        self, now: float, max_age: Optional[float] = None
    ) -> list:
        if self.seconds <= 0.0:
            return []
        self.prune(now)
        frames = list(self._frames)
        if max_age is not None:
            cutoff = float(now) - float(max_age)
            frames = [frame for frame in frames if frame.captured_at >= cutoff]
        self._frames.clear()
        return frames


class FrameSampler:
    """Time-based sampler. Independent of how fast frames arrive."""

    def __init__(self, analysis_fps: float) -> None:
        self.interval = 1.0 / float(analysis_fps)
        self._next = None

    def due(self, now: float) -> bool:
        moment = float(now)
        next_at = self._next
        if next_at is None:
            self._next = moment + self.interval
            return True
        if moment < next_at - 1e-9:
            return False
        if moment - next_at >= self.interval:
            next_at = moment + self.interval
        else:
            next_at += self.interval
            if next_at <= moment + 1e-9:
                next_at += self.interval
        self._next = next_at
        return True

    def reset(self) -> None:
        self._next = None


class CameraSupervisor(threading.Thread):
    def __init__(
        self,
        camera: CameraConfig,
        capture_config: CaptureConfig,
        motion_config: MotionConfig,
        inference_config: InferenceConfig,
        display: LatestFrame,
        motion_queue: DropOldestQueue,
        inference_queue: DropOldestQueue,
        source_factory: Callable[[], FrameSource],
        bus=None,
        motion_active: Optional[threading.Event] = None,
        max_frames: Optional[int] = None,
        clock: Callable[[], float] = time.monotonic,
        on_reconnect: Optional[Callable[[str], None]] = None,
    ) -> None:
        super().__init__(name="capture-%s" % camera.id, daemon=True)
        self.camera = camera
        self.capture_config = capture_config
        self.motion_config = motion_config
        self.inference_config = inference_config
        self._display = display
        self._motion_queue = motion_queue
        self._inference_queue = inference_queue
        self._source_factory = source_factory
        self._bus = bus
        self._motion_active = motion_active or threading.Event()
        self._max_frames = max_frames
        self._clock = clock
        self._on_reconnect = on_reconnect
        self._stop_event = threading.Event()
        self._state_lock = threading.RLock()
        self._sampler = FrameSampler(inference_config.analysis_fps)
        self._preroll_sampler = FrameSampler(inference_config.analysis_fps)
        self._preroll_s = (
            float(motion_config.preroll_s) if motion_config.enabled else 0.0
        )
        self._preroll = PrerollBuffer(
            self._preroll_s, inference_config.analysis_fps
        )
        self._gate_was_open = False
        self._decode_status = {
            "requested": "auto",
            "actual": "unknown",
            "reason": "camera not opened yet",
        }
        self._preroll_sent = 0
        self._backoff = BackoffPolicy(
            capture_config.backoff_initial_s,
            capture_config.backoff_max_s,
            capture_config.backoff_jitter,
        )
        self._offline = OfflineTracker(capture_config.offline_notify_after_s)

        self.state = CameraState.INIT
        self.state_history = [CameraState.INIT]
        self._index = 0
        self._frames = 0
        self._reconnects = 0
        self._inference_sent = 0
        self._motion_sent = 0
        self._last_frame_at = None

    # -- state ---------------------------------------------------------

    def set_inference_config(self, inference_config) -> None:
        with self._state_lock:
            self.inference_config = inference_config
            self._apply_analysis_fps_locked(inference_config.analysis_fps)

    def set_analysis_fps(self, analysis_fps: float) -> None:
        with self._state_lock:
            self._apply_analysis_fps_locked(analysis_fps)

    def _apply_analysis_fps_locked(self, analysis_fps: float) -> None:
        interval = 1.0 / float(analysis_fps)
        if abs(interval - self._sampler.interval) <= 1e-12:
            return
        self._sampler.interval = interval
        self._sampler.reset()
        self._preroll_sampler.interval = interval
        self._preroll_sampler.reset()
        self._preroll.configure_rate(analysis_fps)

    def _set_state(self, state: CameraState) -> None:
        if state == self.state:
            return
        self.state = state
        self.state_history.append(state)
        if len(self.state_history) > 128:
            del self.state_history[:-128]
        log.debug(
            "camera state changed",
            extra={"event": "camera.state", "camera_id": self.camera.id, "detail": state.value},
        )

    # -- run loop ------------------------------------------------------

    def run(self) -> None:
        attempt = 0
        while not self._stop_event.is_set():
            self._set_state(CameraState.CONNECTING)
            source = self._source_factory()
            opened = False
            try:
                opened = source.open()
            except Exception:
                log.exception(
                    "camera open raised",
                    extra={"event": "camera.open_error", "camera_id": self.camera.id},
                )

            if not opened:
                try:
                    source.close()
                except Exception:
                    pass
                if self._offline.failure(self._clock()):
                    self._publish_offline()
                self._set_state(CameraState.BACKOFF)
                self._reconnects += 1
                if self._stop_event.wait(self._backoff.delay(attempt)):
                    break
                attempt += 1
                continue

            try:
                hardware = getattr(source, "hardware_acceleration", None)
                if callable(hardware):
                    status = hardware()
                    if isinstance(status, dict):
                        with self._state_lock:
                            self._decode_status = dict(status)
            except Exception:
                pass
            self._set_state(CameraState.STREAMING)
            attempt = 0
            if self._reconnects:
                with self._state_lock:
                    self._sampler.reset()
                    self._preroll_sampler.reset()
                    self._preroll.clear()
                    self._gate_was_open = False
                self._notify_reconnect()
            last_frame = self._clock()
            try:
                while not self._stop_event.is_set():
                    image = source.read()
                    now = self._clock()
                    if image is None:
                        if now - last_frame >= self.capture_config.stall_timeout_s:
                            self._set_state(CameraState.STALLED)
                            if self._offline.failure(now):
                                self._publish_offline()
                            break
                        if self._stop_event.wait(0.005):
                            break
                        continue
                    last_frame = now
                    if self._stop_event.is_set():
                        break
                    if self._offline.frame(now):
                        self._publish_online(now)
                    self._publish(image, now)
                    if self._max_frames is not None and self._frames >= self._max_frames:
                        self._stop_event.set()
                        break
            except Exception:
                log.exception(
                    "camera read raised",
                    extra={"event": "camera.read_error", "camera_id": self.camera.id},
                )
            finally:
                try:
                    source.close()
                except Exception:
                    pass

            if self._stop_event.is_set():
                break
            self._set_state(CameraState.BACKOFF)
            self._reconnects += 1
            if self._stop_event.wait(self._backoff.delay(attempt)):
                break
            attempt += 1

        self._set_state(CameraState.CLOSED)

    # -- publishing ----------------------------------------------------

    def _motion_gate_open(self) -> bool:
        if not self.motion_config.enabled:
            return True
        return self._motion_active.is_set()

    def _publish(self, image: np.ndarray, now: float) -> None:
        image = _bounded_frame(image)
        if image is None:
            return
        self._index += 1
        self._frames += 1
        height, width = image.shape[:2]
        frame = Frame(
            camera_id=self.camera.id,
            index=self._index,
            captured_at=now,
            wall_time=time.time(),
            image=image,
            width=int(width),
            height=int(height),
        )
        self._display.put(frame)
        self._last_frame_at = now

        if (
            self.motion_config.enabled
            and self._index % self.motion_config.sample_every == 0
        ):
            self._motion_queue.put(frame)
            self._motion_sent += 1

        with self._state_lock:
            if not self._motion_gate_open():
                if self._preroll_s > 0.0 and self._preroll_sampler.due(now):
                    self._preroll.add(frame, now)
                self._gate_was_open = False
                return

            just_opened = not self._gate_was_open
            self._gate_was_open = True
            if just_opened and self._preroll_s > 0.0:
                buffered = self._preroll.take(
                    now, max_age=self.inference_config.max_frame_age_s
                )
                if buffered:
                    capacity = max(
                        1, int(getattr(self._inference_queue, "maxsize", 4))
                    )
                    keep = max(0, capacity - 1)
                    for old in buffered[-keep:] if keep else []:
                        self._inference_queue.put(old)
                        self._inference_sent += 1
                        self._preroll_sent += 1
            if self._sampler.due(now):
                self._inference_queue.put(frame)
                self._inference_sent += 1

    def _notify_reconnect(self) -> None:
        """Tell the other workers that this camera came back after an outage."""
        log.info(
            "camera reconnected",
            extra={"event": "camera.reconnected", "camera_id": self.camera.id},
        )
        if self._on_reconnect is None:
            return
        try:
            self._on_reconnect(self.camera.id)
        except Exception:
            log.exception(
                "camera reconnect hook failed",
                extra={"event": "camera.reconnect_error", "camera_id": self.camera.id},
            )

    def _publish_offline(self) -> None:
        if self._bus is None:
            return
        self._bus.publish(
            EventRecord(
                camera_id=self.camera.id,
                type=EventType.CAMERA_OFFLINE,
                ts_start=time.time(),
                dedupe_key=None,
            )
        )

    def _publish_online(self, now: float) -> None:
        if self._bus is None:
            return
        self._bus.publish(
            EventRecord(
                camera_id=self.camera.id,
                type=EventType.CAMERA_ONLINE,
                ts_start=time.time(),
                dedupe_key=None,
            )
        )

    # -- lifecycle -----------------------------------------------------

    def request_stop(self) -> None:
        self._stop_event.set()

    def stop(self, timeout: float = 5.0) -> None:
        self.request_stop()
        if not self.is_alive():
            return
        self.join(timeout)
        if self.is_alive():
            log.warning(
                "capture thread did not stop in time",
                extra={"event": "camera.stop_timeout", "camera_id": self.camera.id},
            )

    def stats(self) -> dict:
        return {
            "camera_id": self.camera.id,
            "state": self.state.value,
            "frames": self._frames,
            "reconnects": self._reconnects,
            "inference_sent": self._inference_sent,
            "motion_sent": self._motion_sent,
            "preroll_sent": self._preroll_sent,
            "last_frame_at": self._last_frame_at,
            "decode": dict(self._decode_status),
        }
