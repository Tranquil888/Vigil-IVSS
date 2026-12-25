import hashlib
import io
import json
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from tests.support import FakeBackend
from vigil.analysis.objects import (
    ObjectDetection,
    ObjectDetector,
    event_label_for,
    person_gate,
)
from vigil.analysis.pipeline import InferenceWorker
from vigil.analysis.rules import RuleEngine
from vigil.cli import main
from vigil.config.models import CameraConfig, DetectionConfig, RuleConfig, VigilConfig, ZoneConfig
from vigil.core.records import Frame
from vigil.model_manager import (
    ModelLicenseError,
    ModelError,
    fetch_model,
    list_models,
    remove_model,
    verify_model,
)


class FakeSession:
    def __init__(self, outputs):
        self.outputs = outputs
        self.fed = None
        self.providers = ["CPUExecutionProvider"]

    def run(self, _outputs, feeds):
        self.fed = feeds
        return self.outputs

    def get_providers(self):
        return self.providers

    def get_inputs(self):
        return [SimpleNamespace(name="images")]


def make_detector(tmp_path, outputs=None, **config_kwargs):
    model = tmp_path / "model.onnx"
    model.write_bytes(b"fake-onnx")
    settings = {
        "enabled": True,
        "model": "ssd_mobilenet_v2",
        "input_size": 100,
        "min_score": 0.5,
        "nms_iou": 0.45,
        "objects": ["person", "car"],
    }
    settings.update(config_kwargs)
    cfg = DetectionConfig(**settings)
    session = FakeSession(
        outputs
        if outputs is not None
        else {
            "detection_boxes": [
                [
                    [0.25, 0.1, 0.75, 0.9],
                    [0.25, 0.1, 0.75, 0.9],
                    [0.3, 0.2, 0.6, 0.7],
                ]
            ],
            "detection_scores": [[0.9, 0.8, 0.7]],
            "detection_classes": [[1, 1, 3]],
        }
    )
    detector = ObjectDetector(
        cfg, model, session_factory=lambda path, providers: session
    )
    return detector, cfg, session


def test_object_detector_decodes_filters_nms_and_preprocesses(tmp_path):
    detector, cfg, session = make_detector(tmp_path)
    assert detector.available is True
    assert detector.status.provider == "CPUExecutionProvider"
    image = np.zeros((100, 200, 3), dtype=np.uint8)
    found = detector.detect(image)
    assert [item.label for item in found] == ["person", "car"]
    person = found[0]
    assert person.score == pytest.approx(0.9)
    assert person.rect == (20, 0, 160, 100)
    feed = session.fed["images"]
    assert feed.shape == (1, 3, 100, 100)
    assert feed.dtype == np.float32
    assert detector.decode(
        [
            np.array(
                [
                    [
                        [
                            [0, 1, 0.9, 0.1, 0.25, 0.9, 0.75],
                            [0, 3, 0.7, 0.2, 0.3, 0.7, 0.6],
                            [0, 2, 0.9, 0.2, 0.3, 0.7, 0.6],
                        ]
                    ]
                ]
            )
        ]
    )[0].label in ("person", "car")


def test_object_detector_degrades_when_disabled_or_missing(monkeypatch):
    disabled = ObjectDetector(DetectionConfig(enabled=False), None)
    assert disabled.available is False
    assert "disabled" in disabled.status.reason
    missing = ObjectDetector(
        DetectionConfig(enabled=True, model_path="/no/such/file.onnx"),
        None,
    )
    assert missing.available is False
    assert missing.detect(np.zeros((10, 10, 3), numpy_uint8())) == []
    # A broken runtime/session must not crash the pipeline.
    model = Path("/tmp/fake-model-test.onnx")
    cfg = DetectionConfig(enabled=True, model_path=str(model))
    # Use an existing temp file via monkeypatch-free wrapper below.
    assert event_label_for("car") == "vehicle"
    assert event_label_for("dog") == "animal"
    assert event_label_for("backpack") == "package"


def numpy_uint8():
    return np.uint8


def test_object_detector_session_error_returns_empty(tmp_path):
    class BrokenSession(FakeSession):
        def run(self, _outputs, feeds):
            raise RuntimeError("boom")

    model = tmp_path / "m.onnx"
    model.write_bytes(b"x")
    detector = ObjectDetector(
        DetectionConfig(enabled=True, objects=["person"]),
        model,
        session_factory=lambda *_: BrokenSession(None),
    )
    assert detector.detect(np.zeros((10, 10, 3), dtype=np.uint8)) == []


def test_person_gate_keeps_only_supported_faces():
    faces = [(30, 30, 40, 40), (140, 140, 40, 40)]
    people = [ObjectDetection("person", 0.9, (10, 10, 100, 100))]
    assert person_gate(faces, people) == [(30, 30, 40, 40)]
    assert person_gate(faces, []) == []
    assert person_gate(faces, [ObjectDetection("car", 0.9, (0, 0, 200, 200))]) == []


def test_model_manager_list_verify_fetch_and_remove(tmp_path):
    items = list_models(tmp_path)
    names = {item["name"] for item in items}
    assert {"shape_predictor_5_face_landmarks", "ssd_mobilenet_v2"} <= names
    assert all(item["license"] for item in items)
    obj = next(item for item in items if item["name"] == "ssd_mobilenet_v2")
    assert obj["installed"] is False
    assert obj["audit_required"] is True

    model_file = tmp_path / "ssd_mobilenet_v2.onnx"
    payload = b"audited-onnx-weights"
    model_file.write_bytes(payload)
    digest = hashlib.sha256(payload).hexdigest()
    result = verify_model("ssd_mobilenet_v2", tmp_path)
    # The registry has no pinned hash/size until audit, so verification must
    # refuse to claim the file is trusted.
    assert result["ok"] is False
    assert "pinned" in result["reason"].lower()

    # Fetch requires explicit license acceptance and an audited URL/hash.
    with pytest.raises(ModelLicenseError):
        fetch_model("ssd_mobilenet_v2", tmp_path, accept_license=False)
    with pytest.raises(ModelError):
        fetch_model("ssd_mobilenet_v2", tmp_path, accept_license=True)
    with pytest.raises(ModelError):
        fetch_model(
            "ssd_mobilenet_v2",
            tmp_path,
            accept_license=True,
            url="http://example.test/model.onnx",
            sha256=digest,
        )

    def fake_download(url, target):
        assert url.startswith("https://")
        target.write_bytes(payload)

    installed = fetch_model(
        "ssd_mobilenet_v2",
        tmp_path,
        accept_license=True,
        url="https://example.test/model.onnx",
        sha256=digest,
        download_fn=fake_download,
    )
    assert installed["ok"] is True
    assert model_file.read_bytes() == payload
    notice = tmp_path / "ssd_mobilenet_v2.onnx.LICENSE.txt"
    assert notice.is_file()
    assert "audit" in notice.read_text(encoding="utf-8").lower()

    # Wrong hash leaves no final model file.
    other = tmp_path / "other"
    other.mkdir()
    with pytest.raises(ModelError, match="SHA256"):
        fetch_model(
            "ssd_mobilenet_v2",
            other,
            accept_license=True,
            url="https://example.test/model.onnx",
            sha256="0" * 64,
            download_fn=fake_download,
        )
    assert not (other / "ssd_mobilenet_v2.onnx").exists()

    removed = remove_model("ssd_mobilenet_v2", tmp_path)
    assert removed["ok"] is True
    assert not model_file.exists()


def test_rules_engine_zone_enter_leave_loiter_line_count_and_cooldown():
    zone = ZoneConfig(
        name="walkway",
        points=[(0.2, 0.2), (0.8, 0.2), (0.8, 0.8), (0.2, 0.8)],
    )
    camera = CameraConfig(id="front", name="Front", source="0", zones=[zone])
    rules = [
        RuleConfig(name="enter", camera="front", zone="walkway", when=["person"], kind="enter", actions=["notify:a"]),
        RuleConfig(name="leave", camera="front", zone="walkway", when=["person"], kind="leave"),
        RuleConfig(name="loiter", camera="front", zone="walkway", when=["person"], kind="loiter", loiter_s=10),
        RuleConfig(name="cross", camera="front", when=["person"], kind="line", line=[(0.5, 0.0), (0.5, 1.0)], cooldown_s=0),
        RuleConfig(name="count", camera="front", when=["person"], kind="count", count_min=2, cooldown_s=5),
    ]
    cfg = VigilConfig(cameras=[camera], rules=rules)
    engine = RuleEngine(cfg)
    inside = [ObjectDetection("person", 0.9, (40, 40, 20, 20))]  # normalized .4,.4,.2,.2
    outside = [ObjectDetection("person", 0.9, (90, 90, 10, 10))]
    fired = engine.evaluate("front", 100.0, inside, image_size=(100, 100))
    names = {item.rule for item in fired}
    assert "enter" in names
    assert "count" not in names
    fired2 = engine.evaluate("front", 101.0, inside, image_size=(100, 100))
    assert "enter" not in {item.rule for item in fired2}
    assert "loiter" not in {item.rule for item in fired2}
    fired3 = engine.evaluate("front", 111.0, inside, image_size=(100, 100))
    assert "loiter" in {item.rule for item in fired3}
    fired4 = engine.evaluate("front", 112.0, outside, image_size=(100, 100))
    assert "leave" in {item.rule for item in fired4}
    # Count needs two matching detections and obeys cooldown.
    two = [
        ObjectDetection("person", 0.9, (10, 100, 10, 10)),
        ObjectDetection("person", 0.8, (30, 100, 10, 10)),
    ]
    fired5 = engine.evaluate("front", 120.0, two, image_size=(100, 100))
    assert "count" in {item.rule for item in fired5}
    fired6 = engine.evaluate("front", 121.0, two, image_size=(100, 100))
    assert "count" not in {item.rule for item in fired6}
    # Line crossing: move a detection from x=0.3 to x=0.7 at y=0.5.
    line_engine = RuleEngine(
        VigilConfig(rules=[RuleConfig(name="cross", kind="line", when=["person"], line=[(0.5, 0.0), (0.5, 1.0)])])
    )
    left = [ObjectDetection("person", 0.9, (30, 50, 5, 5))]
    right = [ObjectDetection("person", 0.9, (70, 50, 5, 5))]
    assert line_engine.evaluate("front", 1.0, left, image_size=(100, 100)) == []
    fired_line = line_engine.evaluate("front", 2.0, right, image_size=(100, 100))
    assert [item.rule for item in fired_line] == ["cross"]


def test_pipeline_object_events_person_gate_and_missing_detector_fallback():
    cfg = VigilConfig(
        face={
            "min_votes": 1,
            "min_tracklet_observations": 1,
            "min_face_px": 10,
            "min_face_px_embed": 10,
        },
        detection={
            "enabled": True,
            "person_gate_faces": True,
            "objects": ["person"],
            "event_cooldown_s": 5.0,
        },
        motion={"enabled": False},
    )

    class FakeObjectDetector:
        available = True
        status = SimpleNamespace(available=True, reason="ready")

        def __init__(self, detections=None):
            self.detections = detections or [ObjectDetection("person", 0.95, (10, 10, 100, 100))]
            self.calls = 0

        def detect(self, image):
            self.calls += 1
            return list(self.detections)

    backend = FakeBackend(rects=[(30, 30, 40, 40), (140, 140, 40, 40)])
    detector = FakeObjectDetector()
    worker = InferenceWorker(
        config=cfg,
        backend=backend,
        object_detector=detector,
    )
    image = np.zeros((200, 200, 3), dtype=np.uint8)
    frame = Frame(camera_id="front", index=1, captured_at=10.0, wall_time=1000.0, image=image)
    events = worker.process(frame)
    object_events = [event for event in events if event.type == "person"]
    assert len(object_events) == 1
    assert object_events[0].detail["label"] == "person"
    assert object_events[0].detail["count"] == 1
    overlays = worker.overlays.get("front", now=10.0)
    face_overlays = [item for item in overlays if item.kind not in ("person", "vehicle", "animal", "package", "object")]
    assert len(face_overlays) == 1
    # Cooldown suppresses a second object event inside 5 seconds.
    frame2 = Frame(camera_id="front", index=2, captured_at=10.2, wall_time=1001.0, image=image)
    events2 = worker.process(frame2)
    assert [event for event in events2 if event.type == "person"] == []
    frame3 = Frame(camera_id="front", index=3, captured_at=15.0, wall_time=1006.0, image=image)
    events3 = worker.process(frame3)
    assert any(event.type == "person" for event in events3)

    # Missing/unavailable detector falls back to full-frame face detection.
    unavailable = FakeObjectDetector()
    unavailable.available = False
    worker2 = InferenceWorker(
        config=cfg,
        backend=FakeBackend(rects=[(30, 30, 40, 40), (140, 140, 40, 40)]),
        object_detector=unavailable,
    )
    worker2.process(Frame(camera_id="front", index=1, captured_at=20.0, wall_time=2000.0, image=image))
    overlays2 = worker2.overlays.get("front", now=20.0)
    face_overlays2 = [item for item in overlays2 if item.kind not in ("person", "vehicle", "animal", "package", "object")]
    assert len(face_overlays2) == 2


def test_cli_models_list_verify_and_fetch_license_gate(tmp_path):
    def run(argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main(argv)
        return code, out.getvalue(), err.getvalue()

    config = tmp_path / "config.toml"
    config.write_text("", encoding="utf-8")
    models_dir = tmp_path / "models"
    code, out, err = run(
        [
            "models",
            "list",
            "--json",
            "--models-dir",
            str(models_dir),
            "--config",
            str(config),
            "--data-dir",
            str(tmp_path / "data"),
        ]
    )
    assert code == 0, err
    data = json.loads(out)
    assert any(item["name"] == "ssd_mobilenet_v2" for item in data)
    code, out, err = run(
        [
            "models",
            "fetch",
            "ssd_mobilenet_v2",
            "--models-dir",
            str(models_dir),
            "--config",
            str(config),
            "--data-dir",
            str(tmp_path / "data"),
        ]
    )
    assert code == 2
    assert "license" in err.lower()
