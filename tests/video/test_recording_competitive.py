import time
from pathlib import Path

import cv2
import numpy as np
import pytest

from vigil.config.models import (
    CameraConfig,
    CaptureConfig,
    InferenceConfig,
    MotionConfig,
    RecordConfig,
    VigilConfig,
)
from vigil.core.bus import EventBus
from vigil.core.records import EventRecord, EventType
from vigil.paths import cache_dir, recordings_dir
from vigil.storage.recordings import RecordingStore, StorageManager
from vigil.storage.schema import create_schema, make_engine
from vigil.video.clips import ClipError, ClipService
from vigil.video.recording import (
    BackendStatus as RecordingBackendStatus,
    CameraRecorder,
    OpenCVSegmentWriter,
    RecordingManager,
    backend_status,
    relative_segment_path,
)


def make_store(tmp_path):
    engine = make_engine(tmp_path / "vigil.db")
    create_schema(engine)
    return RecordingStore(engine)


def make_video(path, frames=12, fps=12, size=(64, 48)):
    writer = cv2.VideoWriter(
        str(path), cv2.VideoWriter_fourcc(*"mp4v"), float(fps), size
    )
    assert writer.isOpened()
    for index in range(frames):
        frame = np.full((size[1], size[0], 3), index * 15 % 255, dtype=np.uint8)
        frame[0 : min(size[1], 6), 0 : min(size[0], 6 + index)] = 255
        writer.write(frame)
    writer.release()
    return path


def test_segment_paths_are_portable_and_collision_safe(tmp_path):
    stamp = time.mktime((2026, 12, 24, 10, 5, 9, 0, 0, -1))
    first = relative_segment_path("front", stamp)
    assert first.endswith(".mp4")
    assert "front" in first
    assert "2026-12-24" in first
    existing = {first}
    second = relative_segment_path("front", stamp, existing=existing)
    assert second != first
    assert second.endswith(".mp4")
    assert not Path(first).is_absolute()


def test_backend_status_honest_fallback_and_ffmpeg_detection(tmp_path, monkeypatch):
    cfg = VigilConfig(record={"enabled": True})
    monkeypatch.setattr("vigil.video.recording.ffmpeg_path", lambda *args: None)
    monkeypatch.setattr("vigil.video.recording.pyav_available", lambda: False)
    status = backend_status(cfg.record, cfg.record)
    assert isinstance(status, RecordingBackendStatus)
    assert status.available is True
    assert status.mode == "opencv_reencode"
    assert "re-encode" in status.reason.lower() or "fallback" in status.reason.lower()

    monkeypatch.setattr(
        "vigil.video.recording.pyav_available", lambda: True
    )
    status = backend_status(cfg.record, cfg.record)
    assert status.mode == "pyav_copy"

    monkeypatch.setattr(
        "vigil.video.recording.ffmpeg_path", lambda *args: "/usr/bin/ffmpeg"
    )
    status = backend_status(cfg.record, cfg.record)
    assert status.mode == "ffmpeg_copy"
    assert status.available is True

    disabled = backend_status(RecordConfig(enabled=False), RecordConfig(enabled=False))
    assert disabled.available is False
    assert disabled.mode == "off"


def test_opencv_segment_writer_rotates_and_commits_atomically(tmp_path):
    root = tmp_path / "recordings"
    cache = tmp_path / "cache"
    committed = []
    writer = OpenCVSegmentWriter(
        camera_id="front",
        recordings_root=root,
        cache_root=cache,
        segment_s=1.0,
        fps=10.0,
        on_segment=committed.append,
    )
    frame = np.full((48, 64, 3), 80, dtype=np.uint8)
    assert writer.write(frame, now=100.0) == []
    assert writer.write(frame, now=100.5) == []
    rotated = writer.write(frame, now=101.1)
    assert len(rotated) == 1
    first = rotated[0]
    assert first.camera_id == "front"
    assert first.start_ts == pytest.approx(100.0)
    assert first.end_ts == pytest.approx(101.1)
    assert Path(first.abs_path).is_file()
    assert len(list(cache.glob("*.mp4"))) == 1
    assert committed == [first]
    final = writer.close(now=102.0)
    assert len(final) == 1
    assert final[0].abs_path != first.abs_path
    assert Path(final[0].abs_path).is_file()
    assert not list(cache.glob("*.mp4"))
    assert len(committed) == 2


def test_recording_manager_records_local_video_to_index_and_files(tmp_path):
    source = make_video(tmp_path / "sample.mp4", frames=14, fps=14)
    cfg = VigilConfig(
        record={"enabled": True, "segment_s": 1.0, "mode": "continuous"},
        cameras=[CameraConfig(id="front", name="Front", source=str(source))],
    )
    cfg.record.dir = str(tmp_path / "recordings")
    cfg.record.cache_dir = str(tmp_path / "cache")
    store = make_store(tmp_path)
    manager = RecordingManager(cfg, tmp_path, store=store, ffmpeg_bin="")
    manager.start()
    try:
        deadline = time.time() + 6.0
        while time.time() < deadline and store.count() == 0:
            time.sleep(0.05)
        # Stop finalises the active segment even if the clip finishes quickly.
        manager.stop(timeout=5.0)
    finally:
        manager.stop(timeout=2.0)
    rows = store.segments()
    assert rows, manager.stats()
    row = rows[0]
    assert row["camera_id"] == "front"
    path = Path(cfg.record.dir) / row["path"]
    assert path.is_file()
    assert row["size_bytes"] > 0
    assert row["start_ts"] <= row["end_ts"]
    assert manager.stats()[0]["state"] in ("stopped", "recording", "completed")
    assert not list((tmp_path / "cache").glob("*.mp4"))


def test_storage_manager_retention_quota_orphans_and_flags(tmp_path):
    root = tmp_path / "recordings"
    root.mkdir()
    store = make_store(tmp_path)
    files = {}
    for name, age_days, flags, locked in (
        ("keep-recent", 0.5, {}, False),
        ("keep-motion", 8.0, {"has_motion": True}, False),
        ("delete-continuous", 5.0, {}, False),
        ("keep-event", 20.0, {"has_event": True}, False),
        ("delete-old-event", 40.0, {"has_event": True}, False),
        ("keep-locked", 100.0, {}, True),
    ):
        target = root / "front" / (name + ".mp4")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"x" * 100)
        files[name] = (target, age_days, flags, locked)
        now = time.time()
        store.add(
            "front",
            "front/" + name + ".mp4",
            now - age_days * 86400 - 10,
            now - age_days * 86400,
            size_bytes=100,
            **flags,
            locked=locked,
        )
    # Add a row whose file is missing.
    store.add("front", "front/missing.mp4", 100.0, 110.0, size_bytes=50)
    # Add an orphan file on disk.
    orphan = root / "gate" / "2026-12-24" / "10" / "00-00.mp4"
    orphan.parent.mkdir(parents=True, exist_ok=True)
    orphan.write_bytes(b"orphan")
    cfg = RecordConfig(
        enabled=True,
        continuous_days=3,
        motion_days=14,
        event_days=30,
        detection_days=30,
        alert_days=30,
        max_size_gb=0,
        min_free_gb=0,
    )
    storage = StorageManager(store, root, cfg, clock=time.time)
    result = storage.cleanup_once(now=time.time())
    remaining = {row["path"] for row in store.segments()}
    assert "front/keep-recent.mp4" in remaining
    assert "front/keep-motion.mp4" in remaining
    assert "front/keep-event.mp4" in remaining
    assert "front/keep-locked.mp4" in remaining
    assert "front/delete-continuous.mp4" not in remaining
    assert "front/delete-old-event.mp4" not in remaining
    assert "front/missing.mp4" not in remaining
    assert not files["delete-continuous"][0].exists()
    assert files["keep-locked"][0].exists()
    assert "gate/2026-12-24/10/00-00.mp4" in remaining
    assert result["missing_files"] >= 1
    assert result["orphans_registered"] >= 1

    # Event bus flags mark overlapping segments for event retention.
    bus = EventBus()
    storage2 = StorageManager(store, root, cfg, bus=bus, clock=time.time)
    now = time.time()
    seg = store.add("side", "side/e.mp4", now - 20, now - 10, size_bytes=10)
    target = root / "side" / "e.mp4"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(b"x")
    bus.publish(
        EventRecord(
            camera_id="side",
            type=EventType.STRANGER,
            ts_start=now - 18,
            ts_end=now - 12,
        )
    )
    storage2.drain_events()
    assert store.get(seg)["has_event"] == 1


def test_storage_manager_quota_and_min_free_space(tmp_path):
    root = tmp_path / "recordings"
    root.mkdir()
    store = make_store(tmp_path)
    for index, size in enumerate((60, 50, 40)):
        target = root / "front" / ("s%d.mp4" % index)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"x" * size)
        store.add(
            "front",
            "front/s%d.mp4" % index,
            float(index * 10),
            float(index * 10 + 10),
            size_bytes=size,
        )
    cfg = RecordConfig(
        enabled=True,
        continuous_days=3650,
        motion_days=3650,
        event_days=3650,
        max_size_gb=80 / (1024**3),
        min_free_gb=0,
    )
    storage = StorageManager(store, root, cfg)
    result = storage.cleanup_once(now=1000.0)
    remaining = store.segments()
    assert sum(row["size_bytes"] for row in remaining) <= 80
    assert result["deleted_quota"] >= 1
    assert result["deleted_bytes"] >= 60

    # Free-space emergency deletion deletes oldest unlocked files.
    cfg2 = RecordConfig(
        enabled=True,
        continuous_days=3650,
        motion_days=3650,
        event_days=3650,
        max_size_gb=0,
        min_free_gb=1 / (1024**3),
    )
    storage2 = StorageManager(
        store,
        root,
        cfg2,
        free_space_fn=lambda path: (1000, 1000, 0),
    )
    result2 = storage2.cleanup_once(now=1000.0)
    assert result2["deleted_free_space"] >= 1
    assert store.count() <= 1


def test_clip_service_exports_reencode_redacts_and_reports_errors(tmp_path):
    root = tmp_path / "recordings"
    root.mkdir()
    store = make_store(tmp_path)
    seg_path = root / "front" / "a.mp4"
    seg_path.parent.mkdir(parents=True, exist_ok=True)
    make_video(seg_path, frames=8, fps=8)
    now = time.time()
    store.add(
        "front",
        "front/a.mp4",
        now - 10,
        now,
        size_bytes=seg_path.stat().st_size,
    )
    clips = ClipService(store, root, ffmpeg_bin="")
    output = tmp_path / "out" / "clip.mp4"
    result = clips.export_clip("front", now - 10, now, output)
    assert result["mode"] == "opencv_reencode"
    assert output.is_file() and output.stat().st_size > 0
    assert result["segments"] == 1
    capture = cv2.VideoCapture(str(output))
    assert capture.isOpened()
    ok, frame = capture.read()
    capture.release()
    assert ok and frame is not None

    redacted = tmp_path / "out" / "redacted.mp4"
    result2 = clips.export_clip("front", now - 10, now, redacted, redact=True)
    assert result2["redacted"] is True
    assert redacted.is_file()

    with pytest.raises(ClipError):
        clips.export_clip("front", now + 100, now + 200, tmp_path / "none.mp4")


def test_app_context_owns_recording_and_storage_lifecycle(tmp_path):
    from vigil.core.app_context import AppContext

    source = make_video(tmp_path / "app.mp4", frames=8, fps=8)
    cfg = VigilConfig(
        record={
            "enabled": True,
            "segment_s": 1.0,
            "mode": "continuous",
            "dir": str(tmp_path / "recordings"),
            "cache_dir": str(tmp_path / "cache"),
        },
        cameras=[CameraConfig(id="front", name="Front", source=str(source))],
    )
    context = AppContext(cfg, data_path=tmp_path / "data")
    try:
        context.start()
        stats = context.stats()
        assert "recordings" in stats and "storage" in stats
        assert context.recordings.camera_ids == ["front"]
        assert context.storage_manager.is_alive()
        assert context.recordings.status()["root"] == str(tmp_path / "recordings")
    finally:
        context.shutdown(timeout=3.0)
    assert not context.storage_manager.is_alive()


def test_recording_paths_follow_config_overrides(tmp_path):
    cfg = VigilConfig(
        record={"enabled": True, "dir": "", "cache_dir": ""},
    )
    assert recordings_dir(cfg, tmp_path) == tmp_path / "recordings"
    assert cache_dir(cfg, tmp_path) == tmp_path / "cache" / "segments"
    cfg.record.dir = str(tmp_path / "custom-rec")
    cfg.record.cache_dir = str(tmp_path / "custom-cache")
    assert recordings_dir(cfg, tmp_path) == tmp_path / "custom-rec"
    assert cache_dir(cfg, tmp_path) == tmp_path / "custom-cache"
