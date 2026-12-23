import time

import numpy as np

from vigil.config.models import CameraConfig, CaptureConfig, InferenceConfig, MotionConfig
from vigil.core.queues import DropOldestQueue, LatestFrame
from vigil.video.capture import CameraSupervisor, FrameSampler
from vigil.video.source import FakeSource
from vigil.video.state import CameraState


def camera(camera_id="front"):
    return CameraConfig(id=camera_id, name="Front", source="fake://")


def capture_config(**overrides):
    values = dict(
        stall_timeout_s=0.2,
        backoff_initial_s=0.01,
        backoff_max_s=0.02,
        backoff_jitter=0.0,
        offline_notify_after_s=0.0,
    )
    values.update(overrides)
    return CaptureConfig(**values)


def inference_config():
    return InferenceConfig(analysis_fps=5.0, queue_size=4)


def test_frame_sampler_emits_at_the_configured_rate():
    sampler = FrameSampler(analysis_fps=5)
    timestamps = [index / 30.0 for index in range(60)]
    forwarded = [ts for ts in timestamps if sampler.due(ts)]
    assert len(forwarded) == 10
    assert forwarded[0] == 0.0


def test_sampler_reset_starts_a_fresh_interval():
    sampler = FrameSampler(analysis_fps=5)
    assert sampler.due(0.0) is True
    assert sampler.due(0.1) is False
    sampler.reset()
    assert sampler.due(0.1) is True


def test_display_gets_every_frame_and_inference_is_sampled():
    display = LatestFrame()
    motion = DropOldestQueue(2)
    inference = DropOldestQueue(4)
    source = FakeSource(frame_count=60, read_delay=1 / 30.0)
    supervisor = CameraSupervisor(
        camera=camera(),
        capture_config=capture_config(),
        motion_config=MotionConfig(enabled=False),
        inference_config=inference_config(),
        display=display,
        motion_queue=motion,
        inference_queue=inference,
        source_factory=lambda: source,
        max_frames=60,
    )
    supervisor.start()
    supervisor.join(5.0)

    assert not supervisor.is_alive()
    assert display.generation == 60
    # 60 frames at 30 fps over 2 s, sampled at 5 fps. Windows timer
    # granularity can stretch the run, so the ceiling only proves sampling.
    sent = supervisor.stats()["inference_sent"]
    assert 8 <= sent < 30


def test_supervisor_keeps_trying_after_open_failures():
    display = LatestFrame()
    attempts = {"count": 0}

    def factory():
        attempts["count"] += 1
        if attempts["count"] <= 2:
            return FakeSource(frame_count=1, open_failures=1)
        return FakeSource(frame_count=3)

    supervisor = CameraSupervisor(
        camera=camera(),
        capture_config=capture_config(),
        motion_config=MotionConfig(enabled=False),
        inference_config=inference_config(),
        display=display,
        motion_queue=DropOldestQueue(2),
        inference_queue=DropOldestQueue(4),
        source_factory=factory,
        max_frames=3,
    )
    supervisor.start()
    supervisor.join(5.0)

    assert attempts["count"] >= 3
    assert supervisor.stats()["reconnects"] >= 2
    assert display.generation == 3


def test_a_stalled_stream_is_reopened():
    display = LatestFrame()
    made = {"count": 0}

    def factory():
        made["count"] += 1
        if made["count"] == 1:
            return FakeSource(frame_count=100, stall_after=2)
        return FakeSource(frame_count=2)

    supervisor = CameraSupervisor(
        camera=camera(),
        capture_config=capture_config(stall_timeout_s=0.05),
        motion_config=MotionConfig(enabled=False),
        inference_config=inference_config(),
        display=display,
        motion_queue=DropOldestQueue(2),
        inference_queue=DropOldestQueue(4),
        source_factory=factory,
        max_frames=4,
    )
    supervisor.start()
    supervisor.join(5.0)

    assert CameraState.STALLED in supervisor.state_history
    assert made["count"] >= 2


def test_stop_closes_the_supervisor():
    supervisor = CameraSupervisor(
        camera=camera(),
        capture_config=capture_config(),
        motion_config=MotionConfig(enabled=False),
        inference_config=inference_config(),
        display=LatestFrame(),
        motion_queue=DropOldestQueue(2),
        inference_queue=DropOldestQueue(4),
        source_factory=lambda: FakeSource(frame_count=10_000, read_delay=0.01),
    )
    supervisor.start()
    time.sleep(0.05)
    supervisor.stop(timeout=2.0)
    assert not supervisor.is_alive()
    assert supervisor.state == CameraState.CLOSED


def test_the_reconnect_hook_fires_when_the_stream_returns():
    seen = []
    made = {"count": 0}

    def factory():
        made["count"] += 1
        if made["count"] == 1:
            return FakeSource(frame_count=1, open_failures=1)
        return FakeSource(frame_count=2)

    supervisor = CameraSupervisor(
        camera=camera(),
        capture_config=capture_config(),
        motion_config=MotionConfig(enabled=False),
        inference_config=inference_config(),
        display=LatestFrame(),
        motion_queue=DropOldestQueue(2),
        inference_queue=DropOldestQueue(4),
        source_factory=factory,
        max_frames=2,
        on_reconnect=seen.append,
    )
    supervisor.start()
    supervisor.join(5.0)

    assert made["count"] >= 2
    assert seen == ["front"]


def test_the_reconnect_hook_stays_quiet_on_the_first_open():
    seen = []
    supervisor = CameraSupervisor(
        camera=camera(),
        capture_config=capture_config(),
        motion_config=MotionConfig(enabled=False),
        inference_config=inference_config(),
        display=LatestFrame(),
        motion_queue=DropOldestQueue(2),
        inference_queue=DropOldestQueue(4),
        source_factory=lambda: FakeSource(frame_count=2),
        max_frames=2,
        on_reconnect=seen.append,
    )
    supervisor.start()
    supervisor.join(5.0)

    assert seen == []


def test_oversized_frames_are_downscaled_before_queueing(monkeypatch):
    import vigil.video.capture as capture

    monkeypatch.setattr(capture, "MAX_FRAME_SIDE", 64)
    display = LatestFrame()
    supervisor = CameraSupervisor(
        camera=camera(),
        capture_config=capture_config(),
        motion_config=MotionConfig(enabled=False),
        inference_config=inference_config(),
        display=display,
        motion_queue=DropOldestQueue(2),
        inference_queue=DropOldestQueue(4),
        source_factory=lambda: FakeSource(
            frame_count=1,
            width=128,
            height=96,
            frame_factory=lambda _index: np.zeros((96, 128, 3), dtype=np.uint8),
        ),
        max_frames=1,
    )
    supervisor.start()
    supervisor.join(5.0)

    frame = display.latest()
    assert frame is not None
    assert max(frame.image.shape[:2]) <= 64
    assert supervisor.stats()["inference_sent"] == 1


def test_motion_disabled_does_not_fill_the_motion_queue():
    motion = DropOldestQueue(2)
    inference = DropOldestQueue(8)
    supervisor = CameraSupervisor(
        camera=camera(),
        capture_config=capture_config(),
        motion_config=MotionConfig(enabled=False),
        inference_config=inference_config(),
        display=LatestFrame(),
        motion_queue=motion,
        inference_queue=inference,
        source_factory=lambda: FakeSource(),
    )
    image = np.zeros((48, 64, 3), dtype=np.uint8)
    for index in range(6):
        supervisor._publish(image, index * 0.1)
    assert motion.qsize() == 0
    assert supervisor.stats()["motion_sent"] == 0


def test_preroll_frames_reach_inference_when_motion_opens():
    import threading

    motion_active = threading.Event()
    motion = DropOldestQueue(2)
    inference = DropOldestQueue(8)
    supervisor = CameraSupervisor(
        camera=camera(),
        capture_config=capture_config(),
        motion_config=MotionConfig(
            enabled=True, preroll_s=0.4, sample_every=1
        ),
        inference_config=InferenceConfig(
            analysis_fps=10.0, queue_size=8, max_frame_age_s=5.0
        ),
        display=LatestFrame(),
        motion_queue=motion,
        inference_queue=inference,
        source_factory=lambda: FakeSource(),
        motion_active=motion_active,
    )
    image = np.zeros((48, 64, 3), dtype=np.uint8)
    for index in range(6):
        supervisor._publish(image, index * 0.1)
    assert inference.qsize() == 0

    motion_active.set()
    supervisor._publish(image, 0.6)
    frames = []
    while True:
        frame = inference.get(timeout=0)
        if frame is None:
            break
        frames.append(frame.captured_at)

    assert [round(value, 3) for value in frames] == [0.2, 0.3, 0.4, 0.5, 0.6]
    assert supervisor.stats()["preroll_sent"] == 4


def test_zero_preroll_sends_only_the_current_frame():
    import threading

    motion_active = threading.Event()
    inference = DropOldestQueue(8)
    supervisor = CameraSupervisor(
        camera=camera(),
        capture_config=capture_config(),
        motion_config=MotionConfig(enabled=True, preroll_s=0.0, sample_every=1),
        inference_config=InferenceConfig(
            analysis_fps=10.0, queue_size=8, max_frame_age_s=5.0
        ),
        display=LatestFrame(),
        motion_queue=DropOldestQueue(2),
        inference_queue=inference,
        source_factory=lambda: FakeSource(),
        motion_active=motion_active,
    )
    image = np.zeros((48, 64, 3), dtype=np.uint8)
    for index in range(6):
        supervisor._publish(image, index * 0.1)
    assert inference.qsize() == 0
    motion_active.set()
    supervisor._publish(image, 0.6)
    frames = []
    while True:
        frame = inference.get(timeout=0)
        if frame is None:
            break
        frames.append(frame.captured_at)
    assert [round(value, 3) for value in frames] == [0.6]
    assert supervisor.stats()["preroll_sent"] == 0
