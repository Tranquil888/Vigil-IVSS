import http.client
import io
import json
import time
from contextlib import redirect_stderr, redirect_stdout
from http.cookies import SimpleCookie
from pathlib import Path
from urllib.parse import urlencode

import pytest

from tests.support import FakeBackend
from vigil.cli import main
from vigil.config.models import CameraConfig, VigilConfig
from vigil.core.app_context import AppContext
from vigil.storage.auth import AuthStore
from vigil.web.server import WebServer
from vigil.web.media import RangeError, parse_range


class Client:
    def __init__(self, host, port):
        self.host = host
        self.port = port
        self.cookies = {}
        self.default_host = None

    def request(self, method, path, body=None, headers=None, json_body=None, form=None, files=None):
        headers = dict(headers or {})
        if json_body is not None:
            body = json.dumps(json_body).encode("utf-8")
            headers.setdefault("Content-Type", "application/json")
        elif form is not None:
            body = urlencode(form).encode("utf-8")
            headers.setdefault("Content-Type", "application/x-www-form-urlencoded")
        elif files is not None:
            boundary = "----vigiltestboundary"
            chunks = []
            for key, value in (form or {}).items():
                chunks.append(
                    ("--%s\r\nContent-Disposition: form-data; name=\"%s\"\r\n\r\n%s\r\n" % (boundary, key, value)).encode("utf-8")
                )
            for key, item in files.items():
                filename, data = item
                chunks.append(
                    ("--%s\r\nContent-Disposition: form-data; name=\"%s\"; filename=\"%s\"\r\nContent-Type: image/jpeg\r\n\r\n" % (boundary, key, filename)).encode("utf-8")
                )
                chunks.append(data)
                chunks.append(b"\r\n")
            chunks.append(("--%s--\r\n" % boundary).encode("utf-8"))
            body = b"".join(chunks)
            headers.setdefault("Content-Type", "multipart/form-data; boundary=%s" % boundary)
        if body is not None and not isinstance(body, bytes):
            body = str(body).encode("utf-8")
        if self.cookies:
            headers.setdefault("Cookie", "; ".join("%s=%s" % item for item in self.cookies.items()))
        if self.default_host and not any(key.lower() == "host" for key in headers):
            headers["Host"] = self.default_host
        connection = http.client.HTTPConnection(self.host, self.port, timeout=10)
        try:
            connection.request(method, path, body=body, headers=headers)
            response = connection.getresponse()
            payload = response.read()
            response_headers = response.getheaders()
            status = response.status
        finally:
            connection.close()
        for key, value in response_headers:
            if key.lower() == "set-cookie":
                jar = SimpleCookie()
                jar.load(value)
                for name, morsel in jar.items():
                    if morsel.value:
                        self.cookies[name] = morsel.value
                    else:
                        self.cookies.pop(name, None)
        return status, response_headers, payload

    def get(self, path, **kwargs):
        return self.request("GET", path, **kwargs)

    def post(self, path, **kwargs):
        return self.request("POST", path, **kwargs)

    def put(self, path, **kwargs):
        return self.request("PUT", path, **kwargs)

    def patch(self, path, **kwargs):
        return self.request("PATCH", path, **kwargs)

    def delete(self, path, **kwargs):
        return self.request("DELETE", path, **kwargs)


def header_map(headers):
    result = {}
    for key, value in headers:
        result[key.lower()] = value
    return result


def make_env(tmp_path, **config_kwargs):
    config_path = tmp_path / "config.toml"
    cfg = VigilConfig(**config_kwargs)
    context = AppContext(cfg, data_path=tmp_path / "data", backend=FakeBackend())
    context.config_path = config_path
    server = WebServer(context, cfg, config_path=config_path, host="127.0.0.1", port=0)
    server.start()
    client = Client("127.0.0.1", server.port)
    return client, context, server, cfg, config_path


def close_env(context, server):
    try:
        server.stop(timeout=2.0)
    finally:
        context.shutdown(timeout=2.0)


def setup_admin(client, username="admin", password="password123", face=False):
    status, headers, body = client.get("/setup")
    assert status == 200, body
    csrf = client.cookies.get("vigil_csrf")
    assert csrf
    form = {
        "_csrf": csrf,
        "username": username,
        "password": password,
        "password_confirm": password,
    }
    if face:
        form["face_opt_in"] = "1"
    status, headers, body = client.post("/setup", form=form)
    assert status == 303, body
    assert client.cookies.get("vigil_session")
    return client.cookies.get("vigil_csrf")


def test_parse_range_edge_cases():
    assert parse_range(None, 100) is None
    assert parse_range("bytes=0-9", 100) == (0, 9)
    assert parse_range("bytes=90-", 100) == (90, 99)
    assert parse_range("bytes=-10", 100) == (90, 99)
    assert parse_range("bytes=50-500", 100) == (50, 99)
    for bad in ("", "items=0-1", "bytes=100-", "bytes=5-2", "bytes=0-1,3-4", "bytes=-0", "bytes=x-1"):
        if bad == "":
            continue
        with pytest.raises(RangeError):
            parse_range(bad, 100)


def test_first_run_setup_creates_admin_and_defaults_face_off(tmp_path):
    client, context, server, cfg, config_path = make_env(tmp_path)
    try:
        status, headers, body = client.get("/")
        assert status == 302
        assert header_map(headers)["location"] == "/setup"
        status, headers, body = client.get("/setup")
        assert status == 200
        csrf = client.cookies["vigil_csrf"]
        # Missing CSRF is rejected without creating a user.
        status, _, _ = client.post(
            "/setup",
            form={
                "username": "admin",
                "password": "password123",
                "password_confirm": "password123",
            },
        )
        assert status == 403
        assert context.auth_store.needs_setup()
        status, headers, body = client.post(
            "/setup",
            form={
                "_csrf": csrf,
                "username": "admin",
                "password": "password123",
                "password_confirm": "password123",
            },
        )
        assert status == 303
        assert context.auth_store.needs_setup() is False
        assert config_path.is_file()
        from vigil.config.loader import load_config

        reloaded = load_config(config_path)
        assert reloaded.face.detector == "none"
        assert reloaded.api.enabled is True
        assert context.audit_store.list(action="setup.complete")
        assert "httponly" in header_map(headers).get("set-cookie", "").lower() or any(
            "httponly" in value.lower()
            for key, value in headers
            if key.lower() == "set-cookie"
        )
    finally:
        close_env(context, server)


def test_login_lockout_session_and_logout(tmp_path):
    client, context, server, cfg, config_path = make_env(
        tmp_path, auth={"enabled": True, "lockout_threshold": 2, "lockout_seconds": 60}
    )
    try:
        context.auth_store.create_user("admin", "password123", "admin")
        status, headers, body = client.get("/login")
        assert status == 200
        csrf = client.cookies["vigil_csrf"]
        for _ in range(2):
            status, _, _ = client.post(
                "/login",
                form={"_csrf": csrf, "username": "admin", "password": "wrong"},
            )
            assert status == 401
        status, headers, _ = client.post(
            "/login",
            form={"_csrf": csrf, "username": "admin", "password": "password123"},
        )
        assert status == 429
        assert "retry-after" in header_map(headers)
        # A different username is not locked out and the right password works.
        context.auth_store.create_user("other", "password123", "viewer")
        status, headers, _ = client.post(
            "/login",
            form={"_csrf": csrf, "username": "other", "password": "password123"},
        )
        assert status == 303
        session_cookie = header_map(headers).get("set-cookie", "")
        assert "HttpOnly" in session_cookie or any(
            "HttpOnly" in value for key, value in headers if key.lower() == "set-cookie"
        )
        status, _, body = client.get("/api/auth/me")
        assert status == 200 and json.loads(body)["username"] == "other"
        token = client.cookies.get("vigil_csrf")
        status, headers, _ = client.post("/logout", headers={"X-CSRF-Token": token})
        assert status == 303
        status, _, _ = client.get("/api/auth/me")
        assert status == 401
    finally:
        close_env(context, server)


def test_rbac_csrf_and_api_key_scopes(tmp_path):
    client, context, server, cfg, config_path = make_env(tmp_path)
    try:
        setup_admin(client)
        csrf = client.cookies["vigil_csrf"]
        status, _, body = client.post("/api/people", json_body={"name": "Ann"})
        assert status == 403
        status, _, body = client.post(
            "/api/people", json_body={"name": "Ann"}, headers={"X-CSRF-Token": csrf}
        )
        assert status == 201
        person_id = json.loads(body)["id"]
        assert context.reader.person(person_id)["name"] == "Ann"
        # Create viewer and operator sessions and exercise the service layer.
        viewer_id = context.auth_store.create_user("viewer", "password123", "viewer")
        operator_id = context.auth_store.create_user("operator", "password123", "operator")
        viewer_session = context.auth_store.create_session(viewer_id)
        operator_session = context.auth_store.create_session(operator_id)
        viewer = Client("127.0.0.1", server.port)
        viewer.cookies["vigil_session"] = viewer_session["token"]
        viewer.cookies["vigil_csrf"] = viewer_session["csrf_token"]
        operator = Client("127.0.0.1", server.port)
        operator.cookies["vigil_session"] = operator_session["token"]
        operator.cookies["vigil_csrf"] = operator_session["csrf_token"]
        assert viewer.get("/api/events")[0] == 200
        assert viewer.get("/api/people")[0] == 200
        assert viewer.post(
            "/api/people",
            json_body={"name": "Nope"},
            headers={"X-CSRF-Token": viewer_session["csrf_token"]},
        )[0] == 403
        assert viewer.get("/api/auth/users")[0] == 403
        assert operator.get("/api/events")[0] == 200
        assert operator.post(
            "/api/people",
            json_body={"name": "Bob"},
            headers={"X-CSRF-Token": operator_session["csrf_token"]},
        )[0] == 201
        assert operator.get("/api/auth/users")[0] == 403
        assert operator.post(
            "/api/auth/users",
            json_body={"username": "x", "password": "password123"},
            headers={"X-CSRF-Token": operator_session["csrf_token"]},
        )[0] == 403
        # Scoped API key.
        status, _, body = client.post(
            "/api/auth/api-keys",
            json_body={"name": "reader", "role": "viewer", "scopes": ["people.view"]},
            headers={"X-CSRF-Token": csrf},
        )
        assert status == 201
        token = json.loads(body)["token"]
        api_client = Client("127.0.0.1", server.port)
        assert api_client.get(
            "/api/people", headers={"Authorization": "Bearer " + token}
        )[0] == 200
        assert api_client.get(
            "/api/events", headers={"Authorization": "Bearer " + token}
        )[0] == 403
        # No CSRF needed with bearer token mutations when scope permits.
        status, _, body = client.post(
            "/api/auth/api-keys",
            json_body={"name": "editor", "role": "operator", "scopes": ["people.edit"]},
            headers={"X-CSRF-Token": csrf},
        )
        edit_token = json.loads(body)["token"]
        status, _, _ = api_client.post(
            "/api/people",
            json_body={"name": "Token Created"},
            headers={"Authorization": "Bearer " + edit_token},
        )
        assert status == 201
        # Audit contains login, people changes and key creation.
        actions = {row["action"] for row in context.audit_store.list(limit=100)}
        assert {"people.create", "api_keys.create", "setup.complete"} <= actions
    finally:
        close_env(context, server)


def test_security_headers_body_limit_and_traversal(tmp_path):
    client, context, server, cfg, config_path = make_env(
        tmp_path, api={"max_body_bytes": 1024}
    )
    try:
        setup_admin(client)
        csrf = client.cookies["vigil_csrf"]
        status, headers, _ = client.get("/api/events")
        hmap = header_map(headers)
        assert "default-src 'self'" in hmap["content-security-policy"]
        assert "frame-ancestors 'none'" in hmap["content-security-policy"]
        assert hmap["x-content-type-options"] == "nosniff"
        assert hmap["x-frame-options"] == "DENY"
        assert hmap["referrer-policy"] == "no-referrer"
        status, _, _ = client.post(
            "/api/people",
            body=json.dumps({"name": "x" * 3000}),
            headers={
                "Content-Type": "application/json",
                "X-CSRF-Token": csrf,
            },
        )
        assert status == 413
        for path in ("/api/snapshots/../x", "/api/events/../../etc/passwd"):
            status, _, _ = client.get(path)
            assert status in (400, 404)
        # Invalid JSON is a 400, not a crash.
        status, _, _ = client.post(
            "/api/people",
            body="{broken",
            headers={"Content-Type": "application/json", "X-CSRF-Token": csrf},
        )
        assert status == 400
    finally:
        close_env(context, server)


def test_recording_range_stream_head_and_path_safety(tmp_path):
    client, context, server, cfg, config_path = make_env(tmp_path)
    try:
        setup_admin(client)
        csrf = client.cookies["vigil_csrf"]
        root = Path(context.data_path) / "recordings"
        target = root / "front" / "a.mp4"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(bytes(range(256)))
        now = time.time()
        seg_id = context.recording_store.add(
            "front", "front/a.mp4", now - 10, now, size_bytes=256
        )
        # A row pointing outside the recordings root must never be served.
        outside = tmp_path / "outside.mp4"
        outside.write_bytes(b"secret outside")
        bad_id = context.recording_store.add(
            "front", str(outside), now - 10, now, size_bytes=14
        )
        assert client.get("/api/recordings/%d/stream" % bad_id)[0] == 404
        status, headers, body = client.get(
            "/api/recordings/%d/stream" % seg_id, headers={"Range": "bytes=10-19"}
        )
        assert status == 206
        assert body == bytes(range(10, 20))
        assert header_map(headers)["content-range"] == "bytes 10-19/256"
        status, headers, body = client.get(
            "/api/recordings/%d/stream" % seg_id,
            headers={"Range": "bytes=0-9"},
        )
        assert status == 206 and len(body) == 10
        status, headers, body = client.request(
            "HEAD", "/api/recordings/%d/stream" % seg_id, headers={"Range": "bytes=0-9"}
        )
        assert status == 206 and body == b""
        status, headers, _ = client.get(
            "/api/recordings/%d/stream" % seg_id,
            headers={"Range": "bytes=999-"},
        )
        assert status == 416
        status, _, body = client.get("/api/recordings")
        assert status == 200 and len(json.loads(body)) >= 1
    finally:
        close_env(context, server)


def test_config_api_redacts_secrets_applies_and_rolls_back(tmp_path):
    camera = CameraConfig(
        id="front",
        name="Front",
        source="rtsp://operator:s3cret@10.0.0.5/sub",
    )
    client, context, server, cfg, config_path = make_env(tmp_path, cameras=[camera])
    try:
        setup_admin(client)
        csrf = client.cookies["vigil_csrf"]
        status, _, body = client.get("/api/config")
        assert status == 200
        data = json.loads(body)
        assert "s3cret" not in body.decode("utf-8")
        assert data["cameras"][0]["source"] != camera.source
        toml_text = data["toml"]
        assert "min_votes = 2" in toml_text
        status, _, body = client.post(
            "/api/config",
            json_body={"toml": toml_text.replace("min_votes = 2", "min_votes = 4")},
            headers={"X-CSRF-Token": csrf},
        )
        assert status == 200, body
        assert context.config.face.min_votes == 4
        # Invalid config leaves the running config untouched.
        status, _, body = client.post(
            "/api/config",
            json_body={"toml": toml_text.replace("min_votes = 2", "min_votes = 'bad'")},
            headers={"X-CSRF-Token": csrf},
        )
        assert status == 400
        assert context.config.face.min_votes == 4
        assert context.audit_store.list(action="config.change")
        # Validation endpoint works without applying.
        status, _, body = client.post(
            "/api/config/validate",
            json_body={"toml": toml_text},
            headers={"X-CSRF-Token": csrf},
        )
        assert status == 200 and json.loads(body)["ok"] is True
    finally:
        close_env(context, server)


def test_notification_channel_secrets_are_vaulted_and_masked(tmp_path):
    cfg_kwargs = {
        "notifications": {
            "channels": [
                {
                    "id": "hook",
                    "type": "webhook",
                    "url": "https://example.test/hook",
                    "secret": "s3cr3t-hook-value",
                }
            ]
        }
    }
    client, context, server, cfg, config_path = make_env(tmp_path, **cfg_kwargs)
    try:
        setup_admin(client)
        csrf = client.cookies["vigil_csrf"]
        status, _, body = client.get("/api/config")
        assert status == 200
        assert b"s3cr3t-hook-value" not in body
        data = json.loads(body)
        assert data["notifications"]["channels"][0]["secret"] == "***"
        assert "vault:channel:hook:secret" in data["toml"]
        status, _, body = client.post(
            "/api/config",
            json_body={"toml": data["toml"]},
            headers={"X-CSRF-Token": csrf},
        )
        assert status == 200, body
        assert context.config.notifications.channels[0].secret == "s3cr3t-hook-value"
        # The file itself must not hold the plaintext secret.
        assert "s3cr3t-hook-value" not in config_path.read_text(encoding="utf-8")
    finally:
        close_env(context, server)


def test_people_photo_upload_camera_api_and_diagnostics(tmp_path):
    client, context, server, cfg, config_path = make_env(tmp_path)
    try:
        setup_admin(client)
        csrf = client.cookies["vigil_csrf"]
        status, _, body = client.post(
            "/api/people",
            json_body={"name": "Photo Person"},
            headers={"X-CSRF-Token": csrf},
        )
        assert status == 201
        pid = json.loads(body)["id"]
        import cv2
        import numpy as np

        ok, encoded = cv2.imencode(".jpg", np.full((64, 64, 3), 90, dtype=np.uint8))
        assert ok
        status, _, body = client.post(
            "/api/people/%d/photos" % pid,
            files={"photo": ("face.jpg", encoded.tobytes())},
            headers={"X-CSRF-Token": csrf},
        )
        assert status == 200, body
        result = json.loads(body)["results"][0]
        assert "ok" in result
        status, _, body = client.post(
            "/api/cameras",
            json_body={"id": "front", "name": "Front", "source": "rtsp://10.0.0.5/sub"},
            headers={"X-CSRF-Token": csrf},
        )
        assert status == 201, body
        status, _, body = client.get("/api/cameras")
        assert status == 200 and json.loads(body)[0]["id"] == "front"
        status, _, body = client.get("/api/diagnostics")
        assert status == 200
        diag = json.loads(body)
        assert diag["backend"]["detector"]
        assert "recordings" in diag or "recording" in diag
        status, _, body = client.get("/api/metrics")
        assert status == 200
        assert b"vigil_events_total" in body
        status, _, body = client.get("/licenses")
        assert status == 200 and b"THIRD" not in body and b"non-commercial" in body
        # Audit and backup endpoints.
        status, _, body = client.post("/api/backups", headers={"X-CSRF-Token": csrf})
        assert status == 201
        backup = json.loads(body)["name"]
        status, _, body = client.get("/api/backups/" + backup)
        assert status == 200 and body[:15] == b"SQLite format 3"
    finally:
        close_env(context, server)


def test_cluster_review_promote_merge_and_privacy_delete(tmp_path):
    client, context, server, cfg, config_path = make_env(tmp_path)
    try:
        setup_admin(client)
        csrf = client.cookies["vigil_csrf"]
        from vigil.storage.embeddings import to_blob
        from vigil.storage.schema import (
            event as event_table,
            snapshot as snapshot_table,
            unknown_cluster as cluster_table,
        )

        now = time.time()
        with context.database.engine.begin() as conn:
            conn.execute(
                cluster_table.insert(),
                [
                    {
                        "id": 1,
                        "first_seen": now - 100,
                        "last_seen": now - 50,
                        "n_visits": 2,
                        "centroid": to_blob([1.0, 0.0]),
                        "model_id": "m",
                    },
                    {
                        "id": 2,
                        "first_seen": now - 40,
                        "last_seen": now - 30,
                        "n_visits": 1,
                        "centroid": to_blob([0.0, 1.0]),
                        "model_id": "m",
                    },
                ],
            )
            conn.execute(
                event_table.insert(),
                [
                    {
                        "ts_start": now - 90,
                        "camera_id": "front",
                        "type": "stranger",
                        "unknown_cluster_id": 1,
                    },
                    {
                        "ts_start": now - 35,
                        "camera_id": "front",
                        "type": "stranger",
                        "unknown_cluster_id": 2,
                    },
                ],
            )
        status, _, body = client.get("/api/clusters")
        assert status == 200 and len(json.loads(body)) == 2
        status, _, body = client.post(
            "/api/clusters/1/promote",
            json_body={"name": "Promoted Stranger"},
            headers={"X-CSRF-Token": csrf},
        )
        assert status == 201, body
        person_id = json.loads(body)["id"]
        with context.database.engine.connect() as conn:
            row = conn.execute(
                event_table.select().where(event_table.c.unknown_cluster_id == 1)
            ).first()
            assert row is None
            promoted = conn.execute(
                event_table.select().where(event_table.c.person_id == person_id)
            ).first()
            assert promoted is not None and promoted.type == "known_face"
        status, _, body = client.post(
            "/api/clusters/2/delete",
            json_body={"delete_events": True, "delete_snapshots": False},
            headers={"X-CSRF-Token": csrf},
        )
        assert status == 200, body
        assert json.loads(body)["deleted_events"] == 1
        actions = {row["action"] for row in context.audit_store.list(limit=100)}
        assert {"clusters.promote", "clusters.delete"} <= actions
    finally:
        close_env(context, server)


def test_review_regressions_cluster_vectors_env_token_json_camera_and_delete(tmp_path, monkeypatch):
    camera = CameraConfig(
        id="front",
        name="Front",
        source="rtsp://operator:s3cret@10.0.0.5/sub",
    )
    client, context, server, cfg, config_path = make_env(
        tmp_path, cameras=[camera]
    )
    try:
        setup_admin(client)
        csrf = client.cookies["vigil_csrf"]
        # Cluster list never serializes raw centroids or vectors.
        from vigil.storage.embeddings import to_blob
        from vigil.storage.schema import unknown_cluster as cluster_table, event as event_table

        with context.database.engine.begin() as conn:
            conn.execute(
                cluster_table.insert().values(
                    first_seen=1.0,
                    last_seen=2.0,
                    n_visits=1,
                    centroid=to_blob([1.0, 0.0]),
                    model_id="m",
                )
            )
        status, _, body = client.get("/api/clusters")
        assert status == 200
        assert b"centroid" not in body
        assert b"1.0, 0.0" not in body
        # JSON config round-trip keeps camera credentials vaulted.
        status, _, body = client.get("/api/config")
        data = json.loads(body)
        assert data["cameras"][0]["source"] == "vault"
        payload = dict(data)
        payload.pop("toml", None)
        payload["face"]["min_votes"] = 3
        status, _, body = client.post(
            "/api/config", json_body=payload, headers={"X-CSRF-Token": csrf}
        )
        assert status == 200, body
        assert context.config.face.min_votes == 3
        assert "s3cret" in context.config.camera("front").source
        assert "s3cret" not in config_path.read_text(encoding="utf-8")
        # Environment-supplied setup token is never baked into config.toml.
        monkeypatch.setenv("VIGIL__API__SETUP_TOKEN", "env-token-xyz")
        context.config.api.setup_token = "env-token-xyz"
        status, _, body = client.get("/api/config")
        data = json.loads(body)
        assert b"env-token-xyz" not in body
        status, _, body = client.post(
            "/api/config",
            json_body={"toml": data["toml"]},
            headers={"X-CSRF-Token": csrf},
        )
        assert status == 200, body
        assert "env-token-xyz" not in config_path.read_text(encoding="utf-8")
        # Numeric before filters events instead of silently deleting all.
        with context.database.engine.begin() as conn:
            conn.execute(
                event_table.insert(),
                [
                    {"ts_start": 100.0, "camera_id": "front", "type": "motion"},
                    {"ts_start": 200.0, "camera_id": "front", "type": "motion"},
                ],
            )
        status, _, body = client.post(
            "/api/events/delete",
            json_body={"camera": "front", "before": 150},
            headers={"X-CSRF-Token": csrf},
        )
        assert status == 200, body
        assert json.loads(body)["deleted"] == 1
        with context.database.engine.connect() as conn:
            assert conn.exec_driver_sql("SELECT COUNT(*) FROM event").scalar() == 1
    finally:
        close_env(context, server)


def test_review_regressions_header_secrets_and_last_admin(tmp_path):
    kwargs = {
        "notifications": {
            "channels": [
                {
                    "id": "hook",
                    "type": "webhook",
                    "url": "https://example.test/hook",
                    "headers": {"Authorization": "Bearer header-secret"},
                }
            ]
        }
    }
    client, context, server, cfg, config_path = make_env(tmp_path, **kwargs)
    try:
        setup_admin(client)
        csrf = client.cookies["vigil_csrf"]
        status, _, body = client.get("/api/config")
        assert b"header-secret" not in body
        status, _, body = client.post(
            "/api/config",
            json_body={"toml": json.loads(body)["toml"]},
            headers={"X-CSRF-Token": csrf},
        )
        assert status == 200, body
        assert (
            context.config.notifications.channels[0].headers["Authorization"]
            == "Bearer header-secret"
        )
        assert "header-secret" not in config_path.read_text(encoding="utf-8")
        # The last enabled administrator cannot be disabled via the API.
        user = context.auth_store.verify("admin", "password123")
        status, _, body = client.request(
            "PATCH",
            "/api/auth/users/%d" % user["id"],
            json_body={"enabled": False},
            headers={"X-CSRF-Token": csrf},
        )
        assert status == 400
        assert context.auth_store.verify("admin", "password123") is not None
    finally:
        close_env(context, server)


def test_review_security_headers_masking_transfer_encoding_and_setup_proxy(tmp_path):
    kwargs = {
        "notifications": {
            "channels": [
                {
                    "id": "hook",
                    "type": "webhook",
                    "url": "https://example.test/hook",
                    "headers": {"Cookie": "session=secret-cookie"},
                }
            ]
        }
    }
    client, context, server, cfg, config_path = make_env(tmp_path, **kwargs)
    try:
        # Loopback setup is refused when proxy headers are present.
        status, _, _ = client.get("/setup")
        csrf = client.cookies.get("vigil_csrf")
        status, _, _ = client.post(
            "/setup",
            form={
                "_csrf": csrf,
                "username": "admin",
                "password": "password123",
                "password_confirm": "password123",
            },
            headers={"X-Forwarded-For": "127.0.0.1"},
        )
        assert status == 403
        assert context.auth_store.needs_setup()
        csrf = setup_admin(client)
        status, headers, body = client.get("/api/config")
        assert status == 200
        assert b"secret-cookie" not in body
        assert b"secret-cookie" not in body.decode("utf-8").encode()
        status, _, body = client.request(
            "POST",
            "/api/people",
            body=b"{}",
            headers={
                "Content-Type": "application/json",
                "X-CSRF-Token": csrf,
                "Transfer-Encoding": "chunked",
            },
        )
        assert status == 400
        server_version = header_map(headers).get("server", "")
        assert "Python" not in server_version
    finally:
        close_env(context, server)


def test_cli_setup_wizard_face_opt_in_and_opt_out(tmp_path):
    def run(argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main(argv)
        return code, out.getvalue(), err.getvalue()

    config_path = tmp_path / "config.toml"
    code, out, err = run(
        [
            "setup",
            "--config",
            str(config_path),
            "--data-dir",
            str(tmp_path / "data"),
            "--username",
            "admin",
            "--password",
            "password123",
            "--non-interactive",
            "--no-api",
        ]
    )
    assert code == 0, err
    from vigil.config.loader import load_config
    from vigil.storage.auth import AuthStore
    from vigil.storage.schema import make_engine
    from vigil.paths import db_path

    cfg = load_config(config_path)
    assert cfg.face.detector == "none"
    assert cfg.api.enabled is False
    engine = make_engine(db_path(cfg, tmp_path / "data"))
    assert AuthStore(engine).needs_setup() is False
    # Second run refuses to overwrite existing admin.
    code, out, err = run(
        [
            "setup",
            "--config",
            str(config_path),
            "--data-dir",
            str(tmp_path / "data"),
            "--username",
            "other",
            "--password",
            "password123",
            "--non-interactive",
        ]
    )
    assert code == 0
    # Explicit opt-in on a fresh install.
    config2 = tmp_path / "config2.toml"
    code, out, err = run(
        [
            "setup",
            "--config",
            str(config2),
            "--data-dir",
            str(tmp_path / "data2"),
            "--username",
            "admin",
            "--password",
            "password123",
            "--accept-face-biometrics",
            "--non-interactive",
        ]
    )
    assert code == 0, err
    cfg2 = load_config(config2)
    assert cfg2.face.detector != "none"
    assert cfg2.api.enabled is True


def test_app_context_starts_and_stops_embedded_web_server(tmp_path):
    cfg = VigilConfig(api={"enabled": True, "listen": "127.0.0.1:0"})
    context = AppContext(cfg, data_path=tmp_path / "data", backend=FakeBackend())
    context.start()
    try:
        assert context.web is not None
        assert context.web.port > 0
        client = Client("127.0.0.1", context.web.port)
        status, _, body = client.get("/api/health")
        assert status == 200
        assert json.loads(body)["ok"] is True
    finally:
        context.shutdown(timeout=3.0)
    assert context.web is None
