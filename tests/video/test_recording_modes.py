"""Gated stream-copy recording for motion/event modes."""

from __future__ import annotations

import os
import time
from pathlib import Path

import pytest

from vigil.config.models import CameraConfig, RecordConfig, VigilConfig
from vigil.core.bus import EventBus
from vigil.core.records import EventRecord, EventType
from vigil.storage.recordings import RecordingStore
from vigil.storage.schema import camera as camera_table, create_schema, make_engine
from vigil.video.recording import (
    ActivityWindow,
    CameraRecorder,
    RecordingManager,
)


def make_store(tmp_path):
    engine = make_engine(tmp_path / "test.db")
    create_schema(engine)
    return RecordingStore(engine)


def test_activity_window_pre_and_post_roll_and_flags():
    window = ActivityWindow(pre_capture_s=5.0, post_capture_s=10.0)
    window.record("front", "motion", 100.0)
    # Event at 100 keeps segments overlapping [95, 110].
    assert window.should_keep("front", 94.9, 104.0) is True
    assert window.should_keep("front", 80.0, 94.9) is False
    assert window.should_keep("front", 106.0, 116.0) is True
    assert window.should_keep("front", 110.1, 120.0) is False
    assert window.should_keep("back", 95.0, 110.0) is False
    decision = window.evaluate("front", 95.0, 110.0)
    assert decision.keep is True
    assert decision.has_motion is True
    assert decision.has_event is False

    window.record("front", "event", 200.0, ts_end=205.0)
    # The span itself plus post-roll is [195, 215].
    assert window.evaluate("front", 210.0, 220.0).keep is True
    assert window.evaluate("front", 210.0, 220.0).has_event is True
    assert window.evaluate("front", 216.0, 226.0).keep is False


@pytest.mark.parametrize("delta", [-0.1, 0.1])
def test_event_at_segment_boundary_retains_both_segments(delta):
    window = ActivityWindow(pre_capture_s=5.0, post_capture_s=10.0)
    boundary = 1_000_000.0
    window.record("front", "event", boundary + delta)
    left = window.evaluate("front", boundary - 10.0, boundary)
    right = window.evaluate("front", boundary, boundary + 10.0)
    assert left.keep is True, left
    assert right.keep is True, right
    assert left.has_event is True and right.has_event is True
    assert window.evaluate("front", boundary - 30.0, boundary - 20.0).keep is False


def test_motion_mode_uses_stream_copy_not_opencv(tmp_path, monkeypatch):
    monkeypatch.setattr("vigil.video.recording.ffmpeg_path", lambda *args: "/fake/ffmpeg")
    monkeypatch.setattr("vigil.video.recording.pyav_available", lambda: False)
    cfg = VigilConfig(
        record={"enabled": True, "codec": "copy", "mode": "motion", "segment_s": 10},
        cameras=[CameraConfig(id="front", name="Front", source="rtsp://x/sub")],
    )
    captured = []

    class FakeRecorder:
        def __init__(self, config, camera, record_config, recordings_root, cache_root, **kwargs):
            captured.append(
                {
                    "camera": camera,
                    "record_config": record_config,
                    "kwargs": kwargs,
                }
            )
            self.camera = camera
            self.backend = None

        def is_alive(self):
            return False

        def ident(self):
            return None

        def stats(self):
            return {"camera_id": self.camera.id}

        def start(self):
            pass

        def request_stop(self):
            pass

        def stop(self, timeout=0):
            pass

    manager = RecordingManager(
        cfg,
        tmp_path,
        store=make_store(tmp_path),
        recorder_factory=FakeRecorder,
        bus=EventBus(),
    )
    assert len(captured) == 1
    record_config = captured[0]["record_config"]
    assert record_config.codec == "copy"
    assert record_config.mode == "motion"
    assert callable(captured[0]["kwargs"].get("segment_gate"))
    # The global status still reports the real backend, not an OpenCV rewrite.
    assert manager.status()["mode"] == "ffmpeg_copy"


def _cache_name(cache: Path, camera_id: str, stamp: float) -> Path:
    return cache / ("%s-%s.mp4" % (camera_id, time.strftime("%Y%m%d-%H%M%S", time.localtime(stamp))))


def test_gated_recording_commits_only_event_window(tmp_path, monkeypatch):
    monkeypatch.setattr("vigil.video.recording.ffmpeg_path", lambda *args: "/fake/ffmpeg")
    monkeypatch.setattr("vigil.video.recording.pyav_available", lambda: False)
    cfg = VigilConfig(
        record={
            "enabled": True,
            "mode": "event",
            "codec": "copy",
            "segment_s": 10,
            "pre_capture_s": 5,
            "post_capture_s": 10,
        },
        cameras=[CameraConfig(id="front", name="Front", source="rtsp://x/sub")],
    )
    store = make_store(tmp_path)
    bus = EventBus()
    base = float(1_700_000_000)
    cache = tmp_path / "cache"
    recordings = tmp_path / "recordings"
    cache.mkdir()
    recordings.mkdir()
    manager = RecordingManager(
        cfg,
        tmp_path,
        store=store,
        recorder_factory=lambda *a, **k: None,
        bus=bus,
        clock=lambda: base + 100.0,
    )
    record_config = cfg.record_for(cfg.cameras[0])
    recorder = CameraRecorder(
        cfg,
        cfg.cameras[0],
        record_config,
        recordings,
        cache,
        on_segment=manager._on_segment,
        segment_gate=manager.segment_gate,
        clock=lambda: base + 100.0,
    )

    event_ts = base + 50.0
    files = {
        "old": (base + 0.0, base),
        "pre": (base + 40.0, base + 40.0),
        "event": (base + 50.0, base + 50.0),
        "post": (base + 60.0, base + 60.0),
        "new": (base + 90.0, base + 90.0),
    }
    # Event at base+55: window [50, 65]; old is 0..10, new 90..100.
    bus.publish(
        EventRecord(
            camera_id="front",
            type=EventType.STRANGER,
            ts_start=event_ts,
            ts_end=event_ts + 5.0,
        )
    )
    for name, (start, _mtime) in files.items():
        path = _cache_name(cache, "front", start)
        path.write_bytes(b"video-" + name.encode())
        os.utime(path, (start + 10.0, start + 10.0))

    recorder._finalize_ffmpeg_cache(
        str(cache / "front-%Y%m%d-%H%M%S.mp4"), force=True
    )
    rows = {int(round(float(row["start_ts"]))): row for row in store.segments()}
    # Event span [50,55]: window [45,65]. Segments starting 40..50, 50..60
    # and 60..70 overlap it; idle segments 0..10 and 90..100 do not.
    for stamp in (base + 40.0, base + 50.0, base + 60.0):
        key = int(round(stamp))
        assert key in rows, (key, rows)
        assert rows[key]["has_event"] == 1
        assert rows[key]["has_motion"] == 0
        assert (Path(recordings) / rows[key]["path"]).is_file()
    # Idle segments outside the window are never indexed and are removed.
    for stamp in (base + 0.0, base + 90.0):
        assert int(round(stamp)) not in rows
        assert not _cache_name(cache, "front", stamp).exists()


def test_boundary_event_retains_both_adjacent_segments_through_manager(tmp_path, monkeypatch):
    monkeypatch.setattr("vigil.video.recording.ffmpeg_path", lambda *args: "/fake/ffmpeg")
    monkeypatch.setattr("vigil.video.recording.pyav_available", lambda: False)
    cfg = VigilConfig(
        record={
            "enabled": True,
            "mode": "event",
            "codec": "copy",
            "segment_s": 10,
            "pre_capture_s": 5,
            "post_capture_s": 10,
        },
        cameras=[CameraConfig(id="front", name="Front", source="rtsp://x/sub")],
    )
    store = make_store(tmp_path)
    bus = EventBus()
    base = float(1_700_000_000)
    cache = tmp_path / "cache"
    recordings = tmp_path / "recordings"
    cache.mkdir()
    recordings.mkdir()
    manager = RecordingManager(
        cfg,
        tmp_path,
        store=store,
        recorder_factory=lambda *a, **k: None,
        bus=bus,
        clock=lambda: base + 100.0,
    )
    recorder = CameraRecorder(
        cfg,
        cfg.cameras[0],
        cfg.record_for(cfg.cameras[0]),
        recordings,
        cache,
        on_segment=manager._on_segment,
        segment_gate=manager.segment_gate,
        clock=lambda: base + 100.0,
    )
    boundary = base + 50.0
    bus.publish(
        EventRecord(
            camera_id="front",
            type=EventType.STRANGER,
            ts_start=boundary + 0.1,
        )
    )
    boundary = _cache_name(cache, "front", base + 50.0)
    for start in (base + 40.0, base + 50.0):
        path = _cache_name(cache, "front", start)
        path.write_bytes(b"video")
        os.utime(path, (start + 10.0, start + 10.0))
    recorder._finalize_ffmpeg_cache(str(cache / "front-%Y%m%d-%H%M%S.mp4"), force=True)
    assert store.count() == 2
    assert boundary.exists() is False  # moved out of cache into recordings
    assert all(row["has_event"] == 1 for row in store.segments())


def test_gated_copy_defers_decision_until_post_window_elapses(tmp_path, monkeypatch):
    monkeypatch.setattr("vigil.video.recording.ffmpeg_path", lambda *args: "/fake/ffmpeg")
    monkeypatch.setattr("vigil.video.recording.pyav_available", lambda: False)
    cfg = VigilConfig(
        record={
            "enabled": True,
            "mode": "event",
            "codec": "copy",
            "segment_s": 10,
            "pre_capture_s": 5,
            "post_capture_s": 10,
        },
        cameras=[CameraConfig(id="front", name="Front", source="rtsp://x/sub")],
    )
    store = make_store(tmp_path)
    bus = EventBus()
    base = float(1_700_000_000)
    cache = tmp_path / "cache"
    recordings = tmp_path / "recordings"
    cache.mkdir()
    recordings.mkdir()
    current = [base + 15.0]
    manager = RecordingManager(
        cfg,
        tmp_path,
        store=store,
        recorder_factory=lambda *a, **k: None,
        bus=bus,
        clock=lambda: current[0],
    )
    recorder = CameraRecorder(
        cfg,
        cfg.cameras[0],
        cfg.record_for(cfg.cameras[0]),
        recordings,
        cache,
        on_segment=manager._on_segment,
        segment_gate=manager.segment_gate,
        clock=lambda: current[0],
    )
    path = _cache_name(cache, "front", base)
    path.write_bytes(b"video")
    os.utime(path, (base + 10.0, base + 10.0))
    # Segment ends at base+10; post window ends at base+20. Nothing decided yet.
    recorder._finalize_ffmpeg_cache(str(cache / "front-%Y%m%d-%H%M%S.mp4"))
    assert path.exists()
    assert store.count() == 0
    # An event published during the post window keeps the segment.
    bus.publish(
        EventRecord(
            camera_id="front",
            type=EventType.MOTION,
            ts_start=base + 12.0,
        )
    )
    current[0] = base + 21.0
    recorder._finalize_ffmpeg_cache(str(cache / "front-%Y%m%d-%H%M%S.mp4"))
    assert not path.exists()
    rows = store.segments()
    assert len(rows) == 1
    assert rows[0]["has_motion"] == 1
    assert rows[0]["has_event"] == 0


def test_mark_flags_updates_overlapping_committed_segments(tmp_path):
    store = make_store(tmp_path)
    first = store.add("front", "front/a.mp4", 100.0, 110.0)
    second = store.add("front", "front/b.mp4", 120.0, 130.0)
    other = store.add("back", "back/c.mp4", 100.0, 110.0)
    changed = store.mark_flags("front", 104.0, 125.0, has_motion=True, has_event=True)
    assert changed == 2
    assert store.get(first)["has_motion"] == 1
    assert store.get(second)["has_event"] == 1
    assert store.get(other)["has_motion"] == 0
