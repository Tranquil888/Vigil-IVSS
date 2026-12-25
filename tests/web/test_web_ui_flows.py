"""Web UI/API flows: camera and people editing, photos, users, cluster crop."""

from __future__ import annotations

import json
import time
from pathlib import Path

import cv2
import numpy as np
import pytest

from tests.web.test_web_competitive import Client, close_env, make_env, setup_admin
from vigil.config.models import CameraConfig


def _session_client(server, context, username, role):
    user_id = context.auth_store.create_user(username, "password123", role)
    session = context.auth_store.create_session(user_id)
    client = Client("127.0.0.1", server.port)
    client.cookies["vigil_session"] = session["token"]
    client.cookies["vigil_csrf"] = session["csrf_token"]
    return client, session["csrf_token"]


def _jpeg_bytes():
    image = np.zeros((32, 32, 3), dtype=np.uint8)
    image[:, :] = (40, 140, 40)
    ok, encoded = cv2.imencode(".jpg", image)
    assert ok
    return encoded.tobytes()


def test_camera_edit_form_updates_and_keeps_vault_secret(tmp_path):
    camera = CameraConfig(
        id="front",
        name="Front",
        source="rtsp://operator:s3cret@10.0.0.5/sub",
        analysis_stream="sub",
    )
    client, context, server, cfg, config_path = make_env(tmp_path, cameras=[camera])
    try:
        setup_admin(client)
        csrf = client.cookies["vigil_csrf"]
        # Page contains an admin edit form and delete control.
        page = client.get("/cameras")[2].decode("utf-8")
        assert "data-camera-edit" in page
        assert "data-camera-delete" in page
        assert "data-onvif-add" in page or "data-onvif-discover" in page

        # Blank / masked source in an edit preserves the stored credential.
        status, _, body = client.put(
            "/api/cameras/front",
            json_body={
                "name": "Front renamed",
                "enabled": False,
                "source": "",
                "analysis_stream": "main",
                "record_stream": "sub",
                "live_stream": "main",
            },
            headers={"X-CSRF-Token": csrf},
        )
        assert status == 200, body
        updated = context.config.camera("front")
        assert updated.name == "Front renamed"
        assert updated.enabled is False
        assert updated.analysis_stream == "main"
        assert "s3cret" in updated.source
        saved_text = config_path.read_text(encoding="utf-8")
        assert "s3cret" not in saved_text
        assert "vault" in saved_text
        assert context.audit_store.list(action="cameras.save")

        status, _, _ = client.put(
            "/api/cameras/front",
            json_body={"source": "***"},
            headers={"X-CSRF-Token": csrf},
        )
        assert status == 200
        assert "s3cret" in context.config.camera("front").source

        # Viewer/operator cannot mutate camera config.
        viewer, viewer_csrf = _session_client(server, context, "viewer2", "viewer")
        operator, operator_csrf = _session_client(server, context, "operator2", "operator")
        for forbidden, token in ((viewer, viewer_csrf), (operator, operator_csrf)):
            status, _, _ = forbidden.put(
                "/api/cameras/front",
                json_body={"name": "Nope"},
                headers={"X-CSRF-Token": token},
            )
            assert status == 403
            page = forbidden.get("/cameras")[2].decode("utf-8")
            assert "data-camera-edit" not in page
    finally:
        close_env(context, server)


def test_people_edit_flags_and_photo_delete(tmp_path):
    client, context, server, cfg, config_path = make_env(tmp_path)
    try:
        setup_admin(client)
        csrf = client.cookies["vigil_csrf"]
        status, _, body = client.post(
            "/api/people", json_body={"name": "Ann"}, headers={"X-CSRF-Token": csrf}
        )
        assert status == 201
        pid = json.loads(body)["id"]
        status, _, body = client.patch(
            "/api/people/%d" % pid,
            json_body={
                "name": "Ann B",
                "alias": "Annie",
                "role": "staff",
                "enabled": False,
                "notify_enabled": False,
                "watchlist": True,
                "threshold_override": 0.22,
            },
            headers={"X-CSRF-Token": csrf},
        )
        assert status == 200, body
        person = context.reader.person(pid)
        assert person["name"] == "Ann B"
        assert person["alias"] == "Annie"
        assert person["role"] == "staff"
        assert person["enabled"] == 0
        assert person["notify_enabled"] == 0
        assert person["watchlist"] == 1
        assert person["threshold_override"] == pytest.approx(0.22)

        # Upload a deterministic valid photo.
        status, _, body = client.post(
            "/api/people/%d/photos" % pid,
            files={"photo": ("face.jpg", _jpeg_bytes())},
            headers={"X-CSRF-Token": csrf},
        )
        assert status == 200, body
        images = context.people_store.images(pid)
        assert len(images) == 1
        image_id = int(images[0]["id"])
        photo_path = Path(images[0]["path"])
        assert photo_path.is_file()

        page = client.get("/people")[2].decode("utf-8")
        assert "data-person-edit" in page
        assert "data-photo-delete" in page

        # A row that points outside the people directory must never be deleted.
        outside = tmp_path / "outside.jpg"
        outside.write_bytes(b"keep")
        bad_id = context.people_store.add_image(pid, str(outside), "f" * 64)
        status, _, _ = client.delete(
            "/api/people/%d/photos/%d" % (pid, bad_id),
            headers={"X-CSRF-Token": csrf},
        )
        assert status == 400
        assert outside.is_file()

        status, _, body = client.delete(
            "/api/people/%d/photos/%d" % (pid, image_id),
            headers={"X-CSRF-Token": csrf},
        )
        assert status == 200, body
        assert not photo_path.exists()
        assert all(int(row["id"]) != image_id for row in context.people_store.images(pid))
        assert context.audit_store.list(action="people.photo.delete")

        # People edit permission is required.
        viewer, viewer_csrf = _session_client(server, context, "viewer3", "viewer")
        status, _, _ = viewer.delete(
            "/api/people/%d/photos/%d" % (pid, bad_id),
            headers={"X-CSRF-Token": viewer_csrf},
        )
        assert status == 403
    finally:
        close_env(context, server)


def test_cluster_crop_and_admin_controls_on_pages(tmp_path):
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

        from vigil.paths import snapshots_dir

        snap_root = snapshots_dir(cfg, tmp_path / "data")
        snap_root.mkdir(parents=True, exist_ok=True)
        snap_path = snap_root / "snap.jpg"
        snap_path.write_bytes(_jpeg_bytes())
        now = time.time()
        with context.database.engine.begin() as conn:
            cluster_id = int(
                conn.execute(
                    cluster_table.insert().values(
                        first_seen=now - 10,
                        last_seen=now,
                        n_visits=1,
                        centroid=to_blob([1.0, 0.0]),
                        model_id="m",
                    )
                ).inserted_primary_key[0]
            )
            snapshot_id = int(
                conn.execute(
                    snapshot_table.insert().values(
                        path="snap.jpg",
                        sha256="a" * 64,
                        width=32,
                        height=32,
                        created_at=now,
                    )
                ).inserted_primary_key[0]
            )
            conn.execute(
                event_table.insert().values(
                    ts_start=now,
                    camera_id="front",
                    type="stranger",
                    unknown_cluster_id=cluster_id,
                    snapshot_id=snapshot_id,
                )
            )
        status, headers, body = client.get("/api/clusters/%d/crop" % cluster_id)
        assert status == 200
        assert body[:2] == b"\xff\xd8"
        assert headers
        # Viewer can view people/first-level pages but cannot mutate.
        viewer, viewer_csrf = _session_client(server, context, "viewer4", "viewer")
        assert viewer.get("/api/clusters/%d/crop" % cluster_id)[0] == 200
        status, _, body = client.post(
            "/api/auth/api-keys",
            json_body={"name": "ui-key", "role": "viewer"},
            headers={"X-CSRF-Token": csrf},
        )
        assert status == 201, body
        users_page = client.get("/users")[2].decode("utf-8")
        assert "data-user-edit" in users_page
        assert "data-user-delete" in users_page
        assert "data-key-revoke" in users_page
        assert "data-totp-setup" in users_page
        people_page = viewer.get("/people")[2].decode("utf-8")
        assert "data-person-edit" not in people_page
        assert "data-photo-delete" not in people_page
    finally:
        close_env(context, server)
