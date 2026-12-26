"""Visual feedback loop: screenshot key pages with seeded data."""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

import pytest

from tests.browser.test_ui_review import chrome_executable

pytestmark = [pytest.mark.browser]


def test_screenshots_for_visual_review(tmp_path):
    playwright = pytest.importorskip("playwright.sync_api")
    executable = chrome_executable()
    from tests.web.test_web_competitive import close_env, make_env, setup_admin

    client, context, server, cfg, config_path = make_env(
        tmp_path,
        cameras=[
            {
                "id": "front",
                "name": "Front door",
                "source": "rtsp://user:pass@192.168.1.10:554/sub",
            }
        ],
    )
    setup_admin(client)
    csrf = client.cookies["vigil_csrf"]
    client.post("/api/people", json_body={"name": "Demo Person"}, headers={"X-CSRF-Token": csrf})
    client.post(
        "/api/notifications/channels",
        json_body={
            "id": "hook",
            "type": "webhook",
            "url": "https://example.test/hook",
            "secret": "secret-value",
        },
        headers={"X-CSRF-Token": csrf},
    )
    # Seed one event snapshot so the Events gallery/cards render.
    import cv2
    import numpy as np

    from vigil.paths import snapshots_dir
    from vigil.storage.schema import event as event_table, snapshot as snapshot_table

    snap_root = snapshots_dir(cfg, tmp_path / "data")
    snap_root.mkdir(parents=True, exist_ok=True)
    snap_path = snap_root / "seed.jpg"
    ok, encoded = cv2.imencode(".jpg", np.full((180, 320, 3), (40, 90, 140), dtype=np.uint8))
    assert ok
    snap_path.write_bytes(encoded.tobytes())
    now = time.time()
    with context.database.engine.begin() as conn:
        sid = int(
            conn.execute(
                snapshot_table.insert().values(
                    path="seed.jpg",
                    sha256="a" * 64,
                    width=320,
                    height=180,
                    created_at=now,
                )
            ).inserted_primary_key[0]
        )
        conn.execute(
            event_table.insert().values(
                ts_start=now - 60,
                camera_id="front",
                type="stranger",
                snapshot_id=sid,
            )
        )
    artifact_dir = Path(os.environ.get("VIGIL_SCREENSHOT_DIR", tmp_path / "screenshots"))
    artifact_dir.mkdir(parents=True, exist_ok=True)
    try:
        with playwright.sync_playwright() as p:
            launch = {"headless": True, "args": ["--no-sandbox"]}
            if executable:
                launch["executable_path"] = executable
            browser = p.chromium.launch(**launch)
            page = browser.new_page(viewport={"width": 1440, "height": 900})
            console_errors = []
            def collect_console(message):
                if message.type != "error":
                    return
                # The seeded RTSP camera has no live snapshot, so the zone
                # canvas request returns 503 in this offline fixture.
                if "Failed to load resource" in message.text and "503" in message.text:
                    return
                console_errors.append(message.text)

            page.on("console", collect_console)
            page.on("pageerror", lambda error: console_errors.append(str(error)))
            page.goto(server.url + "/login")
            page.wait_for_timeout(200)
            page.screenshot(path=str(artifact_dir / "login.png"), full_page=True)
            page.fill('input[name="username"]', "admin")
            page.fill('input[name="password"]', "password123")
            page.click('button[type="submit"]')
            page.wait_for_url("**/live")
            for route in (
                "live",
                "events",
                "playback",
                "cameras",
                "people",
                "zones",
                "settings",
                "notifications",
                "models",
                "users",
            ):
                response = page.goto(server.url + "/" + route)
                assert response is not None and response.status == 200, route
                page.wait_for_timeout(200)
                page.screenshot(
                    path=str(artifact_dir / (route + ".png")), full_page=True
                )
            assert not console_errors, console_errors
            browser.close()
    finally:
        close_env(context, server)
