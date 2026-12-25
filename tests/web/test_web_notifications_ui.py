"""Notification channel CRUD, license-safe secrets and test delivery."""

from __future__ import annotations

import json

from tests.web.test_web_competitive import Client, close_env, make_env, setup_admin
from vigil.notify.channels import DeliveryResult


def _session_client(server, context, username, role):
    user_id = context.auth_store.create_user(username, "password123", role)
    session = context.auth_store.create_session(user_id)
    client = Client("127.0.0.1", server.port)
    client.cookies["vigil_session"] = session["token"]
    client.cookies["vigil_csrf"] = session["csrf_token"]
    return client, session["csrf_token"]


def test_notification_channel_crud_masks_secrets_and_preserves_on_unchanged_destination(
    tmp_path,
):
    client, context, server, cfg, config_path = make_env(tmp_path)
    try:
        setup_admin(client)
        csrf = client.cookies["vigil_csrf"]
        status, _, body = client.post(
            "/api/notifications/channels",
            json_body={
                "id": "hook",
                "type": "webhook",
                "url": "https://example.test/hook",
                "secret": "s3cret-hook-value",
                "enabled": True,
                "events": ["stranger"],
            },
            headers={"X-CSRF-Token": csrf},
        )
        assert status == 201, body
        created = json.loads(body)
        assert created["id"] == "hook"
        assert created["secret"] == "***"
        assert "s3cret-hook-value" not in body.decode("utf-8")
        assert context.config.notifications.channels[0].secret == "s3cret-hook-value"
        assert "s3cret-hook-value" not in config_path.read_text(encoding="utf-8")
        assert context.secrets.get("channel:hook:secret") == "s3cret-hook-value"

        status, _, body = client.get("/api/notifications/channels")
        assert status == 200
        listed = json.loads(body)
        assert listed[0]["id"] == "hook"
        assert listed[0]["secret"] == "***"

        # Changing an unrelated field with a masked value keeps the vault secret.
        status, _, body = client.patch(
            "/api/notifications/channels/hook",
            json_body={"cooldown_s": 5, "secret": "***"},
            headers={"X-CSRF-Token": csrf},
        )
        assert status == 200, body
        channel = context.config.notifications.channels[0]
        assert channel.cooldown_s == 5
        assert channel.secret == "s3cret-hook-value"
        assert context.secrets.get("channel:hook:secret") == "s3cret-hook-value"

        # Blank secret in an edit means unchanged for the same destination.
        status, _, body = client.patch(
            "/api/notifications/channels/hook",
            json_body={"secret": ""},
            headers={"X-CSRF-Token": csrf},
        )
        assert status == 200, body
        assert context.config.notifications.channels[0].secret == "s3cret-hook-value"

        # Changing the destination without re-entering the secret is rejected.
        status, _, _ = client.patch(
            "/api/notifications/channels/hook",
            json_body={"url": "https://evil.test/hook", "secret": "***"},
            headers={"X-CSRF-Token": csrf},
        )
        assert status == 400
        assert context.config.notifications.channels[0].url == "https://example.test/hook"

        status, _, body = client.patch(
            "/api/notifications/channels/hook",
            json_body={
                "url": "https://example.test/new-hook",
                "secret": "new-secret-value",
            },
            headers={"X-CSRF-Token": csrf},
        )
        assert status == 200, body
        channel = context.config.notifications.channels[0]
        assert channel.url == "https://example.test/new-hook"
        assert channel.secret == "new-secret-value"
        assert context.secrets.get("channel:hook:secret") == "new-secret-value"
        assert "new-secret-value" not in config_path.read_text(encoding="utf-8")

        operator, operator_csrf = _session_client(server, context, "operator-n", "operator")
        viewer, viewer_csrf = _session_client(server, context, "viewer-n", "viewer")
        assert operator.get("/api/notifications/channels")[0] == 200
        assert viewer.get("/api/notifications/channels")[0] == 403
        for forbidden, token in ((operator, operator_csrf), (viewer, viewer_csrf)):
            assert forbidden.post(
                "/api/notifications/channels",
                json_body={"id": "nope", "type": "webhook", "url": "https://example.test/n"},
                headers={"X-CSRF-Token": token},
            )[0] == 403
            assert forbidden.patch(
                "/api/notifications/channels/hook",
                json_body={"enabled": False},
                headers={"X-CSRF-Token": token},
            )[0] == 403
            assert forbidden.delete(
                "/api/notifications/channels/hook",
                headers={"X-CSRF-Token": token},
            )[0] == 403
        actions = {row["action"] for row in context.audit_store.list(limit=100)}
        assert {"notifications.channel.create", "notifications.channel.update"} <= actions

        # Operator page is read-only; admin sees the create form.
        operator_page = operator.get("/notifications")[2].decode("utf-8")
        admin_page = client.get("/notifications")[2].decode("utf-8")
        assert "data-channel-create" not in operator_page
        assert "data-channel-create" in admin_page

        status, _, body = client.delete(
            "/api/notifications/channels/hook", headers={"X-CSRF-Token": csrf}
        )
        assert status == 200, body
        assert context.config.notifications.channels == []
        assert context.audit_store.list(action="notifications.channel.delete")
    finally:
        close_env(context, server)


def test_notification_test_endpoint_records_delivery_and_no_network_when_disabled(
    tmp_path, monkeypatch
):
    client, context, server, cfg, config_path = make_env(tmp_path)
    try:
        setup_admin(client)
        csrf = client.cookies["vigil_csrf"]
        status, _, _ = client.post(
            "/api/notifications/channels",
            json_body={
                "id": "disabled-hook",
                "type": "webhook",
                "url": "https://example.test/hook",
                "secret": "topsecret",
                "enabled": False,
            },
            headers={"X-CSRF-Token": csrf},
        )
        assert status == 201
        status, _, body = client.post(
            "/api/notifications/channels/disabled-hook/test",
            json_body={},
            headers={"X-CSRF-Token": csrf},
        )
        assert status == 200, body
        result = json.loads(body)
        assert result["status"] == "disabled"
        rows = context.reader.notifications(limit=20)
        assert rows and rows[0]["channel"] == "disabled-hook"
        assert rows[0]["status"] == "disabled"
        assert "topsecret" not in body.decode("utf-8")

        status, _, _ = client.post(
            "/api/notifications/channels",
            json_body={
                "id": "live-hook",
                "type": "webhook",
                "url": "https://example.test/hook",
                "secret": "topsecret2",
                "enabled": True,
            },
            headers={"X-CSRF-Token": csrf},
        )
        assert status == 201
        calls = []

        def fake_dispatch(channel, message, **kwargs):
            calls.append((channel.id, message))
            return DeliveryResult("delivered", "", 1, "")

        monkeypatch.setattr("vigil.web.server.dispatch_channel", fake_dispatch)
        status, _, body = client.post(
            "/api/notifications/channels/live-hook/test",
            json_body={},
            headers={"X-CSRF-Token": csrf},
        )
        assert status == 200, body
        result = json.loads(body)
        assert result["status"] == "delivered"
        assert len(calls) == 1
        assert calls[0][0] == "live-hook"
        assert "topsecret2" not in json.dumps(result)
        rows = context.reader.notifications(limit=20)
        assert any(row["channel"] == "live-hook" and row["status"] == "delivered" for row in rows)
        assert context.audit_store.list(action="notifications.channel.test")
    finally:
        close_env(context, server)
