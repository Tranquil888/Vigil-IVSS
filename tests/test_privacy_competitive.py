import base64
import io
import json
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np
import pytest
from sqlalchemy import select

from tests.support import FakeBackend
from vigil.analysis.liveness import LivenessChecker, LivenessResult
from vigil.analysis.pipeline import InferenceWorker
from vigil.cli import main
from vigil.config.models import CameraConfig, LivenessConfig, VigilConfig
from vigil.core.app_context import AppContext
from vigil.core.records import Frame
from vigil.secrets import SecretStore
from vigil.storage.clusters import ClusterStore
from vigil.storage.crypto import EmbeddingCipher
from vigil.storage.embeddings import EmbeddingStore, to_blob
from vigil.storage.schema import (
    create_schema,
    event,
    make_engine,
    snapshot,
    unknown_cluster,
)


def run_cli(argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = main(argv)
    return code, out.getvalue(), err.getvalue()


def make_image(path, value=90):
    ok, encoded = cv2.imencode(".jpg", np.full((96, 96, 3), value, dtype=np.uint8))
    assert ok
    path.write_bytes(encoded.tobytes())
    return path


class BatchBackend(FakeBackend):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.batch_calls = 0

    def embed_batch(self, image, rects):
        self.batch_calls += 1
        return [self.embed(image, rect) for rect in rects]


def test_batch_embedding_matches_single_path_and_calls_once():
    cfg = VigilConfig(
        face={
            "min_votes": 1,
            "min_face_px": 10,
            "min_face_px_embed": 10,
            "min_tracklet_observations": 1,
        }
    )
    rects = [(10, 10, 80, 80), (110, 10, 80, 80)]
    image = np.zeros((200, 200, 3), dtype=np.uint8)
    frame = Frame(camera_id="front", index=1, captured_at=1.0, wall_time=1000.0, image=image)
    single_backend = FakeBackend(rects=rects)
    batch_backend = BatchBackend(rects=rects)
    single = InferenceWorker(config=cfg, backend=single_backend)
    batched = InferenceWorker(config=cfg, backend=batch_backend)
    single.process(frame)
    batched.process(frame)
    assert single_backend.embed_calls == 2
    assert batch_backend.batch_calls == 1
    assert batch_backend.embed_calls == 2
    single_votes = [
        (state.track_id, [vote.decision for vote in state.votes])
        for state in single._states.values()
    ]
    batch_votes = [
        (state.track_id, [vote.decision for vote in state.votes])
        for state in batched._states.values()
    ]
    assert single_votes == batch_votes
    assert single.overlays.get("front", now=1.0)


def test_liveness_defaults_off_missing_model_and_fake_session(tmp_path):
    disabled = LivenessChecker(LivenessConfig(enabled=False))
    assert disabled.available is False
    result = disabled.check(np.zeros((20, 20, 3), dtype=np.uint8), (0, 0, 10, 10))
    assert result.available is False and result.live is None
    missing = LivenessChecker(
        LivenessConfig(enabled=True, model="missing"), tmp_path / "missing.onnx"
    )
    assert missing.available is False
    assert "missing" in missing.reason

    class FakeSession:
        def __init__(self, score):
            self.score = score

        def get_inputs(self):
            return [SimpleNamespace(name="input")]

        def run(self, _outputs, feeds):
            assert feeds["input"].shape == (1, 3, 80, 80)
            return [np.array([[self.score]], dtype=np.float32)]

    model = tmp_path / "live.onnx"
    model.write_bytes(b"fake")
    spoof = LivenessChecker(
        LivenessConfig(enabled=True, threshold=0.5),
        model,
        session_factory=lambda path: FakeSession(0.1),
    )
    assert spoof.available is True
    checked = spoof.check(np.zeros((50, 50, 3), dtype=np.uint8), (5, 5, 30, 30))
    assert checked.available is True
    assert checked.live is False
    assert checked.reason == "spoof_suspected"
    live = LivenessChecker(
        LivenessConfig(enabled=True, threshold=0.5),
        model,
        session_factory=lambda path: FakeSession(0.9),
    ).check(np.zeros((50, 50, 3), dtype=np.uint8), (5, 5, 30, 30))
    assert live.live is True


def test_pipeline_skips_spoofed_face_but_falls_back_when_liveness_missing():
    cfg = VigilConfig(
        face={
            "min_votes": 1,
            "min_face_px": 10,
            "min_face_px_embed": 10,
        }
    )
    image = np.zeros((200, 200, 3), dtype=np.uint8)
    frame = Frame(camera_id="front", index=1, captured_at=2.0, wall_time=1000.0, image=image)

    class SpoofChecker:
        available = True

        def check(self, image, rect):
            return LivenessResult(True, False, 0.05, "spoof_suspected")

    backend = FakeBackend(rects=[(20, 20, 80, 80)])
    worker = InferenceWorker(
        config=cfg, backend=backend, liveness_checker=SpoofChecker()
    )
    worker.process(frame)
    assert backend.embed_calls == 0
    overlays = worker.overlays.get("front", now=2.0)
    assert any("liveness" in item.label.lower() for item in overlays)

    class UnavailableChecker:
        available = False

        def check(self, image, rect):
            return LivenessResult(False, None, None, "missing")

    backend2 = FakeBackend(rects=[(20, 20, 80, 80)])
    worker2 = InferenceWorker(
        config=cfg, backend=backend2, liveness_checker=UnavailableChecker()
    )
    worker2.process(frame)
    assert backend2.embed_calls == 1


def test_embedding_cipher_round_trip_and_encrypted_store(tmp_path):
    cfg = VigilConfig()
    secret_store = SecretStore(tmp_path / "data")
    cipher = EmbeddingCipher(secret_store)
    blob = to_blob(np.array([1.0, 0.0, 0.0], dtype=np.float32))
    encrypted = cipher.encrypt(blob)
    assert encrypted != blob
    assert EmbeddingCipher.is_encrypted(encrypted)
    assert cipher.decrypt(encrypted) == blob
    assert cipher.decrypt(blob) == blob
    # Reloading the key from the same vault decrypts existing rows.
    assert EmbeddingCipher(secret_store).decrypt(encrypted) == blob

    engine = make_engine(tmp_path / "vigil.db")
    create_schema(engine)
    store = EmbeddingStore(engine, cipher=cipher)
    from vigil.storage.people import PeopleStore

    person_id = PeopleStore(engine).add("Ann")
    store.add(person_id, None, "model", np.array([0.6, 0.8, 0.0], dtype=np.float32))
    with engine.connect() as conn:
        raw = conn.execute(select(__import__("vigil.storage.schema", fromlist=["embedding"]).embedding.c.vector)).scalar()
    assert raw.startswith(b"VGENC1:")
    gallery = store.gallery("model")
    assert np.allclose(gallery[person_id][0], [0.6, 0.8, 0.0], atol=1e-5)


def test_cli_clusters_list_merge_split_promote_delete(tmp_path):
    config = tmp_path / "config.toml"
    config.write_text("", encoding="utf-8")
    data = tmp_path / "data"
    engine = make_engine(data / "vigil.db")
    create_schema(engine)
    with engine.begin() as conn:
        conn.execute(
            unknown_cluster.insert(),
            [
                {
                    "id": 1,
                    "first_seen": 100.0,
                    "last_seen": 110.0,
                    "n_visits": 2,
                    "centroid": to_blob([1.0, 0.0]),
                    "model_id": "m",
                },
                {
                    "id": 2,
                    "first_seen": 120.0,
                    "last_seen": 130.0,
                    "n_visits": 1,
                    "centroid": to_blob([0.0, 1.0]),
                    "model_id": "m",
                },
            ],
        )
        conn.execute(
            event.insert(),
            [
                {"ts_start": 100.0, "camera_id": "front", "type": "stranger", "unknown_cluster_id": 1},
                {"ts_start": 105.0, "camera_id": "front", "type": "stranger", "unknown_cluster_id": 1},
                {"ts_start": 120.0, "camera_id": "front", "type": "stranger", "unknown_cluster_id": 2},
            ],
        )
    base = ["--config", str(config), "--data-dir", str(data)]
    code, out, err = run_cli(["clusters", "list", "--json"] + base)
    assert code == 0, err
    assert len(json.loads(out)) == 2

    code, out, err = run_cli(["clusters", "split", "1", "2", "--json"] + base)
    assert code == 0, err
    split = json.loads(out)
    assert split["new_cluster_id"] == 3
    assert split["events"] == 1

    code, out, err = run_cli(["clusters", "merge", "3", "2", "--json"] + base)
    assert code == 0, err
    assert json.loads(out)["id"] == 2

    code, out, err = run_cli(["clusters", "promote", "2", "Promoted", "--json"] + base)
    assert code == 0, err
    promoted = json.loads(out)
    assert promoted["name"] == "Promoted"
    assert promoted["events"] >= 1

    # Cluster 1 still exists; delete without --yes refuses.
    code, out, err = run_cli(["clusters", "delete", "1"] + base)
    assert code == 2
    code, out, err = run_cli(["clusters", "delete", "1", "--yes", "--json"] + base)
    assert code == 0, err
    assert json.loads(out)["deleted_cluster"] is True


def test_cli_people_export_and_delete_dsr_with_audit(tmp_path):
    config = tmp_path / "config.toml"
    config.write_text("", encoding="utf-8")
    tmp_path / "data"
    cfg = VigilConfig()
    context = AppContext(cfg, data_path=tmp_path / "data", backend=FakeBackend())
    try:
        person_id = context.people_store.add("Ann", role="resident")
        photo = make_image(tmp_path / "ann.jpg")
        ok, message = context.add_person_photo(person_id, photo)
        assert ok, message
        now = 1000.0
        with context.database.engine.begin() as conn:
            snap = conn.execute(
                snapshot.insert().values(
                    path=str(tmp_path / "data" / "snapshots" / "s.jpg"),
                    sha256="a" * 64,
                    width=10,
                    height=10,
                    created_at=now,
                )
            )
            snapshot_id = int(snap.inserted_primary_key[0])
            snap_path = Path(tmp_path / "data" / "snapshots" / "s.jpg")
            snap_path.parent.mkdir(parents=True, exist_ok=True)
            snap_path.write_bytes(b"jpeg")
            conn.execute(
                event.insert().values(
                    ts_start=now,
                    camera_id="front",
                    type="known_face",
                    person_id=person_id,
                    snapshot_id=snapshot_id,
                )
            )
    finally:
        context.shutdown(timeout=2.0)

    base = ["--config", str(config), "--data-dir", str(tmp_path / "data")]
    code, out, err = run_cli(["people", "export", str(person_id), "--json"] + base)
    assert code == 0, err
    exported = json.loads(out)
    assert exported["person"]["name"] == "Ann"
    assert len(exported["images"]) == 1
    assert len(exported["embeddings"]) >= 1
    assert exported["event_count"] == 1
    assert len(exported["embeddings"][0]["vector"]) == 3

    code, out, err = run_cli(
        [
            "people",
            "delete",
            str(person_id),
            "--delete-events",
            "--delete-snapshots",
            "--yes",
            "--json",
        ]
        + base
    )
    assert code == 0, err
    result = json.loads(out)
    assert result["deleted"] is True
    assert result["deleted_events"] == 1
    assert not snap_path.exists()
    engine = make_engine(tmp_path / "data" / "vigil.db")
    with engine.connect() as conn:
        assert conn.execute(select(event)).first() is None
        assert conn.execute(select(snapshot)).first() is None
    from vigil.storage.audit import AuditStore

    assert AuditStore(engine).list(action="people.delete")


def test_cli_events_delete_filters_and_requires_confirmation(tmp_path):
    config = tmp_path / "config.toml"
    config.write_text("", encoding="utf-8")
    data = tmp_path / "data"
    engine = make_engine(data / "vigil.db")
    create_schema(engine)
    with engine.begin() as conn:
        conn.execute(
            event.insert(),
            [
                {"ts_start": 100.0, "camera_id": "front", "type": "motion", "person_id": None},
                {"ts_start": 200.0, "camera_id": "gate", "type": "motion", "person_id": None},
            ],
        )
    base = ["--config", str(config), "--data-dir", str(data)]
    code, out, err = run_cli(["events", "delete", "--camera", "front"] + base)
    assert code == 2
    code, out, err = run_cli(
        ["events", "delete", "--camera", "front", "--before", "150", "--yes", "--json"] + base
    )
    assert code == 0, err
    assert json.loads(out)["deleted"] == 1
    with engine.connect() as conn:
        remaining = conn.exec_driver_sql("SELECT camera_id FROM event").fetchall()
    assert [row[0] for row in remaining] == ["gate"]


def test_compliance_templates_exist_and_disclaim_legal_advice():
    root = Path(__file__).resolve().parents[1] / "docs" / "compliance"
    expected = {
        "README.md",
        "signage-and-privacy-notice.md",
        "dpia-starter.md",
        "ropa-starter.md",
        "retention-policy.md",
        "data-subject-request.md",
        "incident-response.md",
    }
    assert expected.issubset({path.name for path in root.iterdir()})
    for name in expected:
        text = (root / name).read_text(encoding="utf-8")
        assert "NOT LEGAL ADVICE" in text
        assert len(text) > 100
    privacy = (root / "signage-and-privacy-notice.md").read_text(encoding="utf-8")
    assert "biometric" in privacy.lower()
    ai_act = (root / "README.md").read_text(encoding="utf-8")
    assert "AI Act" in ai_act
