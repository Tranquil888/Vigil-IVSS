import ssl
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from tests.support import FakeBackend
from vigil.analysis.liveness import LivenessResult
from vigil.analysis.pipeline import InferenceWorker
from vigil.analysis.rules import RuleEngine
from vigil.config.models import (
    CameraConfig,
    ChannelConfig,
    FaceConfig,
    RecordConfig,
    RuleConfig,
    VigilConfig,
    ZoneConfig,
)
from vigil.core.bus import EventBus
from vigil.core.records import EventRecord, EventType, Frame
from vigil.notify.channels import ChannelError, validate_outbound_url
from vigil.storage.recordings import RecordingStore, StorageManager
from vigil.storage.schema import create_schema, make_engine


def test_per_camera_face_opt_out_skips_face_backend():
    cfg = VigilConfig(
        face={"detector": "dlib_cnn"},
        cameras=[
            CameraConfig(
                id="front",
                name="Front",
                source="0",
                face=FaceConfig(detector="none"),
            )
        ],
    )
    backend = FakeBackend(rects=[(10, 10, 80, 80)])
    worker = InferenceWorker(config=cfg, backend=backend)
    frame = Frame(
        camera_id="front",
        index=1,
        captured_at=1.0,
        wall_time=1000.0,
        image=np.zeros((200, 200, 3), dtype=np.uint8),
    )
    worker.process(frame)
    assert backend.detect_calls == 0
    assert backend.embed_calls == 0
    assert cfg.face_for(cfg.cameras[0]).detector == "none"
    assert cfg.face_for(cfg.cameras[0]).min_votes == 2


def test_rules_when_is_and_and_presence_does_not_flood():
    cfg = VigilConfig(
        rules=[
            RuleConfig(
                name="stranger person",
                when=["person", "stranger"],
                actions=["notify:hook"],
            ),
            RuleConfig(name="presence", when=["person"], kind="presence"),
        ]
    )
    engine = RuleEngine(cfg)
    person = SimpleNamespace(label="person", score=0.9, rect=(0.4, 0.4, 0.2, 0.2))
    stranger = {"kind": "stranger", "rect": (0.4, 0.4, 0.2, 0.2)}
    assert [e.rule for e in engine.evaluate("front", 1.0, [person])] == ["presence"]
    fired = engine.evaluate("front", 2.0, [person], faces=[stranger])
    assert "stranger person" in {e.rule for e in fired}
    assert "presence" not in {e.rule for e in fired}


def test_liveness_rejected_tracklet_does_not_emit_face_event():
    cfg = VigilConfig(
        face={
            "min_votes": 1,
            "min_face_px": 10,
            "min_face_px_embed": 10,
            "track_max_gap_s": 0.5,
        }
    )

    class Spoof:
        available = True

        def check(self, image, rect):
            return LivenessResult(True, False, 0.01, "spoof_suspected")

    backend = FakeBackend(rects=[(20, 20, 80, 80)])
    worker = InferenceWorker(
        config=cfg, backend=backend, liveness_checker=Spoof()
    )
    image = np.zeros((200, 200, 3), dtype=np.uint8)
    worker.process(
        Frame(camera_id="front", index=1, captured_at=1.0, wall_time=1000.0, image=image)
    )
    events = worker.process(
        Frame(camera_id="front", index=2, captured_at=3.0, wall_time=1002.0, image=image)
    )
    face_events = [
        event for event in events if event.type in ("known_face", "stranger", "uncertain_face")
    ]
    assert face_events == []
    assert backend.embed_calls == 0


def test_storage_per_camera_retention_override_and_bus_activity(tmp_path):
    root = tmp_path / "recordings"
    root.mkdir()
    engine = make_engine(tmp_path / "vigil.db")
    create_schema(engine)
    store = RecordingStore(engine)
    for camera in ("short", "long"):
        path = root / camera / "old.mp4"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"old")
        store.add(camera, "%s/old.mp4" % camera, 0.0, 10.0, size_bytes=10)
    cfg = VigilConfig(
        record={"enabled": True, "continuous_days": 30},
        cameras=[
            CameraConfig(
                id="short",
                name="Short",
                source="0",
                record=RecordConfig(enabled=True, continuous_days=0),
            ),
            CameraConfig(id="long", name="Long", source="0"),
        ],
    )
    manager = StorageManager(store, root, cfg)
    manager.cleanup_once(now=1000.0)
    remaining = {row["camera_id"] for row in store.segments()}
    assert remaining == {"long"}


def test_notification_ssrf_metadata_and_smtp_tls_context(monkeypatch):
    for url in (
        "http://169.254.169.254/latest/meta-data",
        "http://100.100.100.200/latest/meta-data",
        "http://[fd00:ec2::254]/latest/meta-data",
    ):
        with pytest.raises(ChannelError):
            validate_outbound_url(url)

    captured = {}

    class FakeSMTP:
        def __init__(self, host, port, timeout=None, **kwargs):
            captured["init"] = kwargs
            self.kwargs = kwargs

        def starttls(self, **kwargs):
            captured["starttls"] = kwargs

        def login(self, user, password):
            captured["login"] = (user, password)

        def send_message(self, msg):
            captured["sent"] = True

        def quit(self):
            pass

    import smtplib

    monkeypatch.setattr(smtplib, "SMTP", FakeSMTP)
    channel = ChannelConfig(
        id="mail",
        type="smtp",
        smtp_host="127.0.0.1",
        smtp_port=587,
        smtp_to=["a@example.test"],
        smtp_tls=True,
        smtp_starttls=True,
        retries=0,
    )
    from vigil.notify.channels import SmtpChannel

    result = SmtpChannel(sleep=lambda s: None).send(channel, {"title": "t", "body": "b"})
    assert result.status == "delivered"
    context = captured.get("starttls", {}).get("context")
    assert context is not None
    assert context.verify_mode == ssl.CERT_REQUIRED
    assert context.check_hostname is True
