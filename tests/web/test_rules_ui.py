"""Zone/rule CRUD APIs and editor page permissions/validation."""

from __future__ import annotations

import json

import pytest

from tests.web.test_web_competitive import Client, close_env, make_env, setup_admin
from vigil.config.loader import load_config


def _session_client(server, context, username, role):
    user_id = context.auth_store.create_user(username, "password123", role)
    session = context.auth_store.create_session(user_id)
    client = Client("127.0.0.1", server.port)
    client.cookies["vigil_session"] = session["token"]
    client.cookies["vigil_csrf"] = session["csrf_token"]
    return client, session["csrf_token"]


def test_zone_crud_preserves_config_and_validates_geometry(tmp_path):
    client, context, server, cfg, config_path = make_env(
        tmp_path,
        include=["cameras/*.toml"],
        profiles={"night": {"record": {"continuous_days": 0}}},
        cameras=[
            {
                "id": "front",
                "name": "Front",
                "source": "rtsp://192.168.1.10/sub",
            }
        ],
    )
    try:
        setup_admin(client)
        csrf = client.cookies["vigil_csrf"]
        status, _, body = client.get("/api/cameras/front/zones")
        assert status == 200
        assert json.loads(body)["zones"] == []
        page = client.get("/zones")[2].decode("utf-8")
        assert "zones.js" in page
        assert "data-zones-page" in page
        assert "data-rule-form" in page
        assert 'name="profile"' in page

        payload = {
            "zones": [
                {
                    "name": "walkway",
                    "points": [[0.1, 0.2], [0.8, 0.2], [0.8, 0.9], [0.1, 0.9]],
                    "threshold_pct": 3.0,
                    "exclude": False,
                },
                {
                    "name": "timestamp",
                    "points": [[0, 0], [0.2, 0], [0.2, 0.1], [0, 0.1]],
                    "exclude": True,
                },
            ]
        }
        status, _, body = client.put(
            "/api/cameras/front/zones",
            json_body=payload,
            headers={"X-CSRF-Token": csrf},
        )
        assert status == 200, body
        result = json.loads(body)
        assert result["ok"] is True
        assert result["validated"] is True
        assert result["config_schema"] == 2
        assert len(result["zones"]) == 2
        assert context.config.camera("front").zones[0].name == "walkway"
        assert context.config.camera("front").zones[1].exclude is True
        saved = load_config(config_path)
        assert [zone.name for zone in saved.camera("front").zones] == [
            "walkway",
            "timestamp",
        ]
        assert saved.include == ["cameras/*.toml"]
        assert saved.profiles["night"].record["continuous_days"] == 0
        assert context.audit_store.list(action="cameras.zones")

        status, _, body = client.get("/api/cameras/front/zones")
        assert status == 200
        assert [item["name"] for item in json.loads(body)["zones"]] == [
            "walkway",
            "timestamp",
        ]
        before = config_path.read_text(encoding="utf-8")
        for bad_zones in (
            {"zones": [{"name": "short", "points": [[0, 0], [1, 1]]}]},
            {
                "zones": [
                    {
                        "name": "out",
                        "points": [[-0.1, 0], [1.2, 0], [0.5, 1]],
                    }
                ]
            },
            {
                "zones": [
                    {
                        "name": "bowtie",
                        "points": [[0, 0], [1, 1], [1, 0], [0, 1]],
                    }
                ]
            },
            {
                "zones": [
                    {
                        "name": "flat",
                        "points": [[0.1, 0.1], [0.2, 0.2], [0.3, 0.3]],
                    }
                ]
            },
        ):
            status, _, _ = client.put(
                "/api/cameras/front/zones",
                json_body=bad_zones,
                headers={"X-CSRF-Token": csrf},
            )
            assert status == 400, bad_zones
        assert config_path.read_text(encoding="utf-8") == before
        assert client.put(
            "/api/cameras/front/zones", json_body=payload
        )[0] == 403

        viewer, viewer_csrf = _session_client(server, context, "viewer-z", "viewer")
        operator, operator_csrf = _session_client(
            server, context, "operator-z", "operator"
        )
        assert viewer.get("/api/cameras/front/zones")[0] == 200
        assert viewer.get("/zones")[0] == 403
        for forbidden, token in ((viewer, viewer_csrf), (operator, operator_csrf)):
            assert forbidden.put(
                "/api/cameras/front/zones",
                json_body=payload,
                headers={"X-CSRF-Token": token},
            )[0] == 403
    finally:
        close_env(context, server)


def test_rules_crud_validation_reload_and_rbac(tmp_path):
    client, context, server, cfg, config_path = make_env(
        tmp_path,
        include=["cameras/*.toml"],
        profiles={"night": {"record": {"continuous_days": 0}}},
        cameras=[
            {
                "id": "front",
                "name": "Front",
                "source": "rtsp://192.168.1.10/sub",
            }
        ],
    )
    try:
        csrf = setup_admin(client)
        assert client.get("/api/rules")[2] == b"[]"
        rule_payload = {
            "name": "driveway-line",
            "camera": "front",
            "when": ["person"],
            "kind": "line",
            "line": [[0.5, 0.0], [0.5, 1.0]],
            "actions": ["notify:hook"],
            "cooldown_s": 4,
        }
        status, _, body = client.post(
            "/api/rules", json_body=rule_payload, headers={"X-CSRF-Token": csrf}
        )
        assert status == 201, body
        created = json.loads(body)
        assert created["name"] == "driveway-line"
        assert created["kind"] == "line"
        rules = json.loads(client.get("/api/rules")[2])
        assert [item["name"] for item in rules] == ["driveway-line"]
        assert any(
            rule.name == "driveway-line"
            for rule in context.inference._rule_engine.rules
        )
        saved = load_config(config_path)
        assert saved.rules[0].name == "driveway-line"
        assert saved.include == ["cameras/*.toml"]
        assert saved.profiles["night"].record["continuous_days"] == 0

        status, _, _ = client.post(
            "/api/rules", json_body=rule_payload, headers={"X-CSRF-Token": csrf}
        )
        assert status == 409

        status, _, body = client.patch(
            "/api/rules/driveway-line",
            json_body={"enabled": False, "cooldown_s": 9, "kind": "count", "count_min": 2},
            headers={"X-CSRF-Token": csrf},
        )
        assert status == 200, body
        patched = json.loads(body)
        assert patched["enabled"] is False
        assert patched["cooldown_s"] == 9
        assert patched["kind"] == "count"
        assert patched["count_min"] == 2
        assert any(
            rule.name == "driveway-line" and rule.enabled is False
            for rule in context.inference._rule_engine.rules
        )

        # PATCH can clear optional fields (null/empty line) rather than keeping
        # stale values from the previous rule.
        status, _, body = client.patch(
            "/api/rules/driveway-line",
            json_body={"camera": None, "line": [], "profile": None},
            headers={"X-CSRF-Token": csrf},
        )
        assert status == 200, body
        cleared = json.loads(body)
        assert cleared["camera"] is None
        assert cleared["line"] == []
        assert cleared["profile"] is None
        # The cleared optional fields must also be gone from the persisted
        # config and live reloaded config, not left stale in the TOML file.
        reloaded = load_config(config_path)
        assert reloaded.rules[0].camera is None
        assert reloaded.rules[0].line == []
        assert reloaded.rules[0].profile is None
        assert context.config.rules[0].camera is None
        assert context.config.rules[0].line == []
        assert context.config.rules[0].profile is None

        # Invalid rules fail before touching the file.
        before = config_path.read_text(encoding="utf-8")
        for bad in (
            {"name": "bad-camera", "camera": "missing", "when": ["person"]},
            {
                "name": "bad-line",
                "camera": "front",
                "kind": "line",
                "line": [[0, 0], [1, 1], [0.5, 0.5]],
                "when": ["person"],
            },
            {"name": "bad-kind", "kind": "explode", "when": ["person"]},
        ):
            status, _, _ = client.post(
                "/api/rules", json_body=bad, headers={"X-CSRF-Token": csrf}
            )
            assert status == 400, bad
        assert config_path.read_text(encoding="utf-8") == before
        assert client.patch(
            "/api/rules/missing", json_body={"enabled": False}
        )[0] == 403  # CSRF required
        assert client.patch(
            "/api/rules/missing",
            json_body={"enabled": False},
            headers={"X-CSRF-Token": csrf},
        )[0] == 404

        operator, operator_csrf = _session_client(
            server, context, "operator-r", "operator"
        )
        viewer, viewer_csrf = _session_client(server, context, "viewer-r", "viewer")
        assert operator.get("/api/rules")[0] == 200
        assert viewer.get("/api/rules")[0] == 403
        for forbidden, token in ((operator, operator_csrf), (viewer, viewer_csrf)):
            assert forbidden.post(
                "/api/rules",
                json_body={"name": "nope", "when": ["person"]},
                headers={"X-CSRF-Token": token},
            )[0] == 403
            assert forbidden.patch(
                "/api/rules/driveway-line",
                json_body={"enabled": True},
                headers={"X-CSRF-Token": token},
            )[0] == 403
            assert forbidden.delete(
                "/api/rules/driveway-line",
                headers={"X-CSRF-Token": token},
            )[0] == 403

        actions = {row["action"] for row in context.audit_store.list(limit=100)}
        assert {"rules.create", "rules.update"} <= actions
        status, _, body = client.delete(
            "/api/rules/driveway-line", headers={"X-CSRF-Token": csrf}
        )
        assert status == 200, body
        assert json.loads(client.get("/api/rules")[2]) == []
        assert context.audit_store.list(action="rules.delete")
    finally:
        close_env(context, server)
