from pathlib import Path

import cv2
import numpy as np

from tools import recognition_benchmark as bench
from tools import four_camera_probe as four


def test_backend_names_expands_all():
    assert bench.backend_names("all") == ["dlib_cnn", "insightface"]
    assert bench.backend_names("insightface") == ["insightface"]


def test_summarize_latency_and_stream_capacity():
    stats = bench.summarize_latency([10.0, 20.0, 30.0, 40.0])
    assert stats["n"] == 4
    assert stats["mean"] == 25.0
    assert stats["p50"] == 25.0
    assert stats["max"] == 40.0
    assert bench.summarize_latency([]) == {
        "n": 0,
        "mean": None,
        "p50": None,
        "p95": None,
        "p99": None,
        "max": None,
    }

    capacity = bench.stream_capacity(20.0, 5.0)
    assert capacity["frames_per_second"] == 50.0
    assert capacity["streams_at_analysis_fps"] == 10
    assert bench.stream_capacity(None, 5.0)["streams_at_analysis_fps"] == 0


def test_resolve_videos_limits_and_validates(tmp_path):
    for name in ("a.mp4", "b.mp4", "c.mp4"):
        (tmp_path / name).write_bytes(b"x")
    (tmp_path / "notes.txt").write_text("ignore", encoding="utf-8")
    assert [path.name for path in bench.resolve_videos(str(tmp_path), 2)] == [
        "a.mp4",
        "b.mp4",
    ]
    try:
        bench.resolve_videos(str(tmp_path / "missing"), 1)
    except ValueError as err:
        assert "not found" in str(err)
    else:
        raise AssertionError("missing video dir should fail")


def test_iter_video_frames_samples_strides(tmp_path):
    target = tmp_path / "clip.avi"
    writer = cv2.VideoWriter(
        str(target), cv2.VideoWriter_fourcc(*"MJPG"), 10.0, (64, 48)
    )
    assert writer.isOpened()
    try:
        for index in range(10):
            frame = np.full((48, 64, 3), index * 20, dtype=np.uint8)
            writer.write(frame)
    finally:
        writer.release()
    frames = bench.iter_video_frames([target], max_frames=3, stride=3)
    assert len(frames) == 3
    assert all(frame.shape == (48, 64, 3) for _name, frame in frames)


def test_build_face_config_carries_insightface_settings(tmp_path):
    config = bench.build_face_config(
        "insightface", tmp_path, insightface_model="buffalo_l", det_size=320
    )
    assert config.detector == "insightface"
    assert config.insightface_model == "buffalo_l"
    assert config.insightface_det_size == 320
    assert config.models_dir == str(tmp_path)


def test_four_camera_build_config_selects_insightface(tmp_path):
    paths = [tmp_path / "a.mp4", tmp_path / "b.mp4"]
    config = four.build_config(
        paths,
        tmp_path,
        5.0,
        detector="insightface",
        insightface_model="buffalo_l",
        device="cpu",
    )
    assert config.face.detector == "insightface"
    assert config.face.insightface_model == "buffalo_l"
    assert config.face.models_dir == str(tmp_path)
    assert config.inference.device == "cpu"
    assert len(config.cameras) == 2


def test_iter_video_frames_redistributes_and_spreads_positions(tmp_path):
    short = tmp_path / "short.avi"
    long = tmp_path / "long.avi"
    for path, count in ((short, 2), (long, 20)):
        writer = cv2.VideoWriter(
            str(path), cv2.VideoWriter_fourcc(*"MJPG"), 10.0, (32, 32)
        )
        assert writer.isOpened()
        try:
            for index in range(count):
                frame = np.full((32, 32, 3), min(255, index * 10), dtype=np.uint8)
                writer.write(frame)
        finally:
            writer.release()
    frames = bench.iter_video_frames([short, long], max_frames=6, stride=1)
    assert len(frames) == 6
    names = [name for name, _image in frames]
    assert names.count("short.avi") == 2
    assert names.count("long.avi") == 4


def test_benchmark_reports_detection_only_state(tmp_path, monkeypatch):
    class FakeStatus:
        available = True
        provider = ""
        model = ""
        cuda = False
        reason = "fake"

    class FakeBackend:
        status = FakeStatus()
        can_embed = False

        def __init__(self):
            self.model_id = "dlib_resnet_v1"

        def detect(self, image):
            return [(1, 1, 10, 10)]

        def embed(self, image, rect):
            raise AssertionError("recognition disabled")

        def close(self):
            pass

    monkeypatch.setattr(bench, "create_backend", lambda *a, **k: FakeBackend())
    monkeypatch.setattr(bench, "rss_mb", lambda: 10.0)
    monkeypatch.setattr(bench, "gpu_memory_mb", lambda: None)
    frames = [("a.avi", np.zeros((32, 32, 3), dtype=np.uint8))]
    result = bench.benchmark_backend(
        "dlib_cnn", frames, tmp_path, device="cpu"
    )
    assert result["can_embed"] is False
    assert result["detection_only"] is True
    assert result["embedding_calls"] == 0
    assert result["frames_with_faces"] == 0
