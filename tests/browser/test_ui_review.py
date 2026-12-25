"""Playwright browser E2E flow for the local NVR.

Skipped cleanly when Playwright or a local Chrome/Chromium is unavailable;
CI's browser-e2e job installs both and runs `pytest -m browser`.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
pytestmark = [pytest.mark.browser]


def chrome_executable() -> str | None:
    env = os.environ.get("VIGIL_CHROME")
    if env and Path(env).is_file():
        return env
    for candidate in (
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        "/usr/bin/google-chrome",
        "/usr/bin/chromium",
        "/usr/bin/chromium-browser",
    ):
        if Path(candidate).is_file():
            return candidate
    return None


def _make_fixture(tmp_path: Path) -> Path:
    sys.path.insert(0, str(ROOT / "scripts"))
    from make_h264_fixture import make_h264_fixture

    return make_h264_fixture(tmp_path / "clip.mp4", seconds=2.0, fps=10)


def test_login_add_camera_record_playback_export(tmp_path):
    playwright = pytest.importorskip("playwright.sync_api")
    executable = chrome_executable()
    try:
        clip = _make_fixture(tmp_path)
    except Exception as err:
        pytest.skip("cannot build H.264 fixture: %s" % err)

    from tests.web.test_web_competitive import Client, close_env, make_env, setup_admin

    client, context, server, cfg, config_path = make_env(
        tmp_path,
        record={
            "enabled": True,
            "mode": "continuous",
            "segment_s": 1,
            "ffmpeg_bin": "",
        },
    )
    context.start()
    try:
        setup_admin(client)
        with playwright.sync_playwright() as p:
            launch = {
                "headless": True,
                "args": ["--no-sandbox", "--autoplay-policy=no-user-gesture-required"],
            }
            if executable:
                launch["executable_path"] = executable
            browser = p.chromium.launch(**launch)
            page = browser.new_page(viewport={"width": 1366, "height": 860})
            page.goto(server.url + "/login")
            page.fill('input[name="username"]', "admin")
            page.fill('input[name="password"]', "password123")
            page.click('button[type="submit"]')
            page.wait_for_url("**/live")

            # Add the local H.264 file as a camera through the browser form.
            page.goto(server.url + "/cameras")
            create = page.locator("[data-camera-create]")
            create.locator('input[name="id"]').fill("front")
            create.locator('input[name="name"]').fill("Front door")
            create.locator('input[name="source"]').fill(str(clip))
            create.locator('button[type="submit"]').click()
            page.wait_for_selector("text=Front door", timeout=8000)

            # Wait until a real recording segment is indexed.
            deadline = time.time() + 12.0
            rows = []
            while time.time() < deadline:
                status, _, body = client.get("/api/recordings?camera=front")
                if status == 200 and body:
                    import json

                    rows = json.loads(body)
                    if rows:
                        break
                page.wait_for_timeout(250)
            assert rows, "camera did not record a segment"

            page.goto(server.url + "/playback")
            page.wait_for_selector("[data-playback-list] .timeline-row", timeout=8000)
            # Select the camera and load the last hour explicitly.
            page.select_option('[data-playback] select[name="camera"]', "front")
            page.click('[data-playback] button[type="submit"]')
            page.wait_for_selector("[data-playback-list] .timeline-row", timeout=8000)
            page.locator("[data-playback-list] .timeline-row button").first.click()
            page.wait_for_function(
                "() => { const v=document.querySelector('[data-playback-video]'); return v && v.readyState >= 2 && Number.isFinite(v.duration) && v.duration > 0; }",
                timeout=8000,
            )
            duration = page.evaluate(
                "() => document.querySelector('[data-playback-video]').duration"
            )
            assert duration > 0
            page.wait_for_function(
                "() => { const v=document.querySelector('[data-playback-video]'); return v.currentTime > 0.1; }",
                timeout=8000,
            )

            # Export a clip from the playback form.
            now = time.time()
            start_local = time.strftime("%Y-%m-%dT%H:%M", time.localtime(now - 60))
            end_local = time.strftime("%Y-%m-%dT%H:%M", time.localtime(now + 5))
            export = page.locator("[data-playback-export]")
            export.locator('input[name="start"]').fill(start_local)
            export.locator('input[name="end"]').fill(end_local)
            with page.expect_download(timeout=10000) as download_info:
                export.locator('button[type="submit"]').click()
            download = download_info.value
            target = tmp_path / "export.mp4"
            download.save_as(str(target))
            data = target.read_bytes()
            assert b"ftyp" in data[:64] and len(data) > 200
            ffprobe = shutil.which("ffprobe")
            if ffprobe:
                codec = subprocess.check_output(
                    [
                        ffprobe,
                        "-v",
                        "error",
                        "-select_streams",
                        "v:0",
                        "-show_entries",
                        "stream=codec_name",
                        "-of",
                        "default=nw=1:nk=1",
                        str(target),
                    ],
                    text=True,
                ).strip()
                assert codec == "h264"
            browser.close()
    finally:
        close_env(context, server)
