"""Settings form/config round-trip preserving includes, profiles and secrets."""

from __future__ import annotations

import json
from pathlib import Path

from vigil.config.loader import load_config
from vigil.config.models import VigilConfig
from tests.web.test_web_competitive import close_env, make_env, setup_admin


def test_settings_page_has_essentials_and_advanced_tabs(tmp_path):
    client, context, server, cfg, config_path = make_env(tmp_path)
    try:
        setup_admin(client)
        status, _, body = client.get("/settings")
        assert status == 200
        page = body.decode("utf-8")
        assert "data-settings-tabs" in page
        assert "data-settings-essentials" in page
        assert "data-settings-form" in page
        assert "settings.js" in page
        status, _, js = client.get("/static/settings.js")
        assert status == 200
        assert b"/api/config" in js
        assert b"data-config-path" in js or b"config-path" in js
    finally:
        close_env(context, server)


def test_settings_form_save_round_trips_profiles_includes_and_masked_secrets(
    tmp_path,
):
    client, context, server, cfg, config_path = make_env(
        tmp_path,
        include=["cameras/*.toml"],
        record={"enabled": False, "mode": "continuous", "segment_s": 10},
        notifications={
            "channels": [
                {
                    "id": "hook",
                    "type": "webhook",
                    "url": "https://example.test/hook",
                    "secret": "keep-this-secret",
                }
            ]
        },
        profiles={"night": {"record": {"continuous_days": 0}}},
    )
    try:
        setup_admin(client)
        csrf = client.cookies["vigil_csrf"]
        status, _, body = client.get("/api/config")
        assert status == 200
        data = json.loads(body)
        assert data["notifications"]["channels"][0]["secret"] == "***"
        assert data["profiles"]["night"]["record"]["continuous_days"] == 0
        assert data["include"] == ["cameras/*.toml"]

        payload = {key: value for key, value in data.items() if key not in ("toml", "config_path")}
        payload["record"]["enabled"] = True
        payload["record"]["mode"] = "motion"
        payload["record"]["segment_s"] = 7
        payload["record"]["ffmpeg_bin"] = "/opt/ffmpeg"
        # Blank secret in the form means unchanged.
        payload["notifications"]["channels"][0]["secret"] = ""
        status, _, body = client.post(
            "/api/config",
            json_body=payload,
            headers={"X-CSRF-Token": csrf},
        )
        assert status == 200, body
        assert context.config.record.enabled is True
        assert context.config.record.mode == "motion"
        assert context.config.record.segment_s == 7
        assert context.config.record.ffmpeg_bin == "/opt/ffmpeg"
        assert context.config.profiles["night"].record["continuous_days"] == 0
        assert context.config.include == ["cameras/*.toml"]
        assert context.config.notifications.channels[0].secret == "keep-this-secret"
        saved = config_path.read_text(encoding="utf-8")
        assert "keep-this-secret" not in saved
        assert 'include = ["cameras/*.toml"]' in saved
        assert "[profiles.night.record]" in saved
        assert "ffmpeg_bin" in saved
        # The TOML parses back to the same settings.
        reloaded = load_config(config_path)
        assert reloaded.record.enabled is True
        assert reloaded.record.mode == "motion"
        assert reloaded.profiles["night"].record["continuous_days"] == 0

        before = config_path.read_text(encoding="utf-8")
        bad = {key: value for key, value in payload.items()}
        bad["record"]["segment_s"] = -5
        status, _, _ = client.post(
            "/api/config",
            json_body=bad,
            headers={"X-CSRF-Token": csrf},
        )
        assert status == 400
        assert config_path.read_text(encoding="utf-8") == before
        assert context.config.record.segment_s == 7
    finally:
        close_env(context, server)
