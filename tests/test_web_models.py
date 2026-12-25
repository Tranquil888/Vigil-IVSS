"""Web model manager: license gate, RBAC/CSRF, verification and static assets."""

from __future__ import annotations

import hashlib
import json
import zipfile
from pathlib import Path

import pytest

from tests.web.test_web_competitive import Client, close_env, make_env, setup_admin
from vigil import model_fetch, model_manager
from vigil.model_manager import ModelError, fetch_model, verify_model
from vigil.paths import models_for


def _session_client(server, context, username, role):
    user_id = context.auth_store.create_user(username, "password123", role)
    session = context.auth_store.create_session(user_id)
    client = Client("127.0.0.1", server.port)
    client.cookies["vigil_session"] = session["token"]
    client.cookies["vigil_csrf"] = session["csrf_token"]
    return client, session["csrf_token"]


def test_models_api_requires_license_and_admin(tmp_path, monkeypatch):
    client, context, server, cfg, config_path = make_env(tmp_path)
    try:
        setup_admin(client)
        csrf = client.cookies["vigil_csrf"]
        status, _, body = client.get("/api/models")
        assert status == 200, body
        payload = json.loads(body)
        assert "models" in payload and "backends" in payload
        ids = {item["id"] for item in payload["models"]}
        assert "nanodet_plus_m_1_5x_416" in ids
        assert "insightface_buffalo_s" in ids
        for item in payload["models"]:
            for key in (
                "id",
                "kind",
                "filename",
                "installed",
                "verified",
                "license",
                "notice",
                "size_bytes",
                "source",
                "fetched_path",
            ):
                assert key in item
            assert "secret" not in json.dumps(item).lower() or "non-commercial" in item["notice"].lower()

        calls = []

        def fake_fetch(name, models_dir, *, accept_license=False, **kwargs):
            calls.append((name, Path(models_dir), accept_license, kwargs))
            return {
                "ok": True,
                "name": name,
                "path": str(Path(models_dir) / "fake.onnx"),
                "license": "test",
            }

        monkeypatch.setattr(model_manager, "fetch_model", fake_fetch)
        status, _, body = client.post(
            "/api/models/fetch",
            json_body={"id": "nanodet_plus_m_1_5x_416", "accept_license": False},
            headers={"X-CSRF-Token": csrf},
        )
        assert status == 400
        assert calls == []
        assert not context.audit_store.list(action="models.fetch")

        viewer, viewer_csrf = _session_client(server, context, "viewer1", "viewer")
        operator, operator_csrf = _session_client(server, context, "operator1", "operator")
        assert viewer.get("/api/models")[0] == 403
        assert operator.get("/api/models")[0] == 200
        for forbidden, token in ((viewer, viewer_csrf), (operator, operator_csrf)):
            status, _, _ = forbidden.post(
                "/api/models/fetch",
                json_body={"id": "nanodet_plus_m_1_5x_416", "accept_license": True},
                headers={"X-CSRF-Token": token},
            )
            assert status == 403
        assert calls == []

        status, _, body = client.post(
            "/api/models/fetch",
            json_body={"id": "nanodet_plus_m_1_5x_416", "accept_license": True},
            headers={"X-CSRF-Token": csrf},
        )
        assert status == 200, body
        data = json.loads(body)
        assert data["ok"] is True
        assert data["id"] == "nanodet_plus_m_1_5x_416"
        assert data["license"]
        assert len(calls) == 1
        assert calls[0][0] == "nanodet_plus_m_1_5x_416"
        assert calls[0][2] is True
        rows = context.audit_store.list(action="models.fetch")
        assert rows and rows[0]["target"] == "nanodet_plus_m_1_5x_416"
    finally:
        close_env(context, server)


def test_models_api_never_exposes_license_secret_or_unpinned_url(tmp_path, monkeypatch):
    client, context, server, cfg, config_path = make_env(tmp_path)
    try:
        setup_admin(client)
        csrf = client.cookies["vigil_csrf"]

        def failing_fetch(name, models_dir, **kwargs):
            raise ModelError("SHA256 mismatch")

        monkeypatch.setattr(model_manager, "fetch_model", failing_fetch)
        status, _, body = client.post(
            "/api/models/fetch",
            json_body={"id": "nanodet_plus_m_1_5x_416", "accept_license": True},
            headers={"X-CSRF-Token": csrf},
        )
        assert status == 400
        assert b"SHA256 mismatch" in body
        models_dir = models_for(cfg, tmp_path / "data")
        assert not list(models_dir.glob("*.part")) if models_dir.exists() else True

        # The API never accepts a caller-supplied URL or hash.
        calls = []

        def record_fetch(name, models_dir, **kwargs):
            calls.append(kwargs)
            return {"ok": True, "name": name, "path": "", "license": "Apache-2.0"}

        monkeypatch.setattr(model_manager, "fetch_model", record_fetch)
        status, _, _ = client.post(
            "/api/models/fetch",
            json_body={
                "id": "nanodet_plus_m_1_5x_416",
                "accept_license": True,
                "url": "https://evil.example/model.onnx",
                "sha256": "0" * 64,
            },
            headers={"X-CSRF-Token": csrf},
        )
        assert status == 200
        assert calls and "url" not in calls[0] and "sha256" not in calls[0]

        # A modified installed file fails verification.
        target = Path(calls[0].get("models_dir", models_dir)) if False else models_for(cfg, tmp_path / "data")
        target.mkdir(parents=True, exist_ok=True)
        model_path = target / "nanodet_plus_m_1_5x_416.onnx"
        model_path.write_bytes(b"tampered")
        status, _, body = client.post(
            "/api/models/verify",
            json_body={"id": "nanodet_plus_m_1_5x_416"},
            headers={"X-CSRF-Token": csrf},
        )
        assert status == 200
        result = json.loads(body)
        assert result["ok"] is False
        entry = result["models"][0]
        assert entry["id"] == "nanodet_plus_m_1_5x_416"
        assert entry["verified"] is False
        assert "mismatch" in entry["reason"].lower()
    finally:
        close_env(context, server)


def test_insightface_fetch_routes_through_model_manager(tmp_path, monkeypatch):
    members = {"det_500m.onnx": b"detector-bytes", "w600k_mbf.onnx": b"recognizer-bytes"}
    archive = tmp_path / "tiny.zip"
    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as bundle:
        for name, payload in members.items():
            bundle.writestr(name, payload)
    raw = archive.read_bytes()
    pack = model_fetch.Pack(
        name="testpack",
        url="https://example.test/testpack.zip",
        archive_bytes=len(raw),
        archive_sha256=hashlib.sha256(raw).hexdigest(),
        members=tuple((name, len(payload)) for name, payload in members.items()),
    )
    monkeypatch.setitem(model_fetch.PACKS, "testpack", pack)
    monkeypatch.setitem(
        model_manager.MODEL_REGISTRY,
        "insightface_testpack",
        {
            "kind": "insightface",
            "pack": "testpack",
            "filename": "insightface/testpack/det_500m.onnx",
            "license": "Non-commercial research use only",
            "notice": "test only",
            "audit_required": False,
            "url": pack.url,
            "sha256": pack.archive_sha256,
            "size_bytes": pack.archive_bytes,
            "fetch_command": "test",
        },
    )

    def downloader(url, target):
        assert url == pack.url
        Path(target).write_bytes(raw)

    dest = tmp_path / "models"
    with pytest.raises(model_manager.ModelLicenseError):
        fetch_model("insightface_testpack", dest, accept_license=False, download_fn=downloader)
    assert not dest.exists() or not any(dest.rglob("MODEL.LICENSE.txt"))

    result = fetch_model(
        "insightface_testpack", dest, accept_license=True, download_fn=downloader
    )
    pack_dir = dest / "insightface" / "testpack"
    assert (pack_dir / "det_500m.onnx").read_bytes() == b"detector-bytes"
    assert (pack_dir / "w600k_mbf.onnx").read_bytes() == b"recognizer-bytes"
    notice = (pack_dir / "MODEL.LICENSE.txt").read_text(encoding="utf-8")
    assert "non-commercial research" in notice.lower()
    assert "testpack" in notice
    assert Path(result["path"]) == pack_dir
    verified = verify_model("insightface_testpack", dest)
    assert verified["ok"] is True


def test_models_page_and_static_asset_are_registered(tmp_path):
    client, context, server, cfg, config_path = make_env(tmp_path)
    try:
        setup_admin(client)
        status, headers, body = client.get("/static/models.js")
        assert status == 200
        assert b"/api/models" in body
        status, headers, body = client.get("/models")
        assert status == 200
        page = body.decode("utf-8")
        assert "models.js" in page
        assert "data-models-page" in page
        assert "accept-license" in page
        status, _, sw = client.get("/static/sw.js")
        assert b"/static/models.js" in sw
    finally:
        close_env(context, server)
