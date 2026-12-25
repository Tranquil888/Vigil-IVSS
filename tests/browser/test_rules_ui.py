"""Browser test for the zone/rule editor (canvas polygon + line rule)."""

from __future__ import annotations

import pytest

from tests.browser.test_ui_review import chrome_executable

pytestmark = [pytest.mark.browser]


def test_zone_canvas_and_rule_form(tmp_path):
    playwright = pytest.importorskip("playwright.sync_api")
    executable = chrome_executable()
    from tests.web.test_web_competitive import close_env, make_env, setup_admin

    client, context, server, cfg, config_path = make_env(
        tmp_path,
        cameras=[
            {
                "id": "front",
                "name": "Front door",
                "source": "rtsp://192.168.1.10/sub",
            }
        ],
    )
    try:
        setup_admin(client)
        with playwright.sync_playwright() as p:
            launch = {"headless": True, "args": ["--no-sandbox"]}
            if executable:
                launch["executable_path"] = executable
            browser = p.chromium.launch(**launch)
            page = browser.new_page(viewport={"width": 1366, "height": 900})
            page.goto(server.url + "/login")
            page.fill('input[name="username"]', "admin")
            page.fill('input[name="password"]', "password123")
            page.click('button[type="submit"]')
            page.wait_for_url("**/live")
            page.goto(server.url + "/zones")
            page.wait_for_selector("[data-zone-canvas]")
            canvas = page.locator("[data-zone-canvas]")
            box = canvas.bounding_box()
            assert box and box["width"] > 100
            page.fill("[data-zone-name]", "walkway")
            for fx, fy in ((0.2, 0.2), (0.8, 0.2), (0.8, 0.8), (0.2, 0.8)):
                page.mouse.click(
                    box["x"] + box["width"] * fx,
                    box["y"] + box["height"] * fy,
                )
            page.click("[data-zone-finish]")
            page.click("[data-zone-save]")
            page.wait_for_function(
                "() => (document.querySelector('[data-zone-status]').textContent || '').includes('saved and applied')",
                timeout=8000,
            )
            assert "walkway" in page.locator("[data-zone-list]").inner_text()
            # Reload proves the zone came back from the saved config/API.
            page.reload()
            page.wait_for_function(
                "() => (document.querySelector('[data-zone-list]').innerText || '').includes('walkway')",
                timeout=8000,
            )
            assert "walkway" in page.locator("[data-zone-list]").inner_text()

            # Draw a line and create a line-crossing rule.
            page.click("[data-zone-line-mode]")
            page.mouse.click(box["x"] + box["width"] * 0.5, box["y"] + box["height"] * 0.1)
            page.mouse.click(box["x"] + box["width"] * 0.5, box["y"] + box["height"] * 0.9)
            form = page.locator("[data-rule-form]")
            form.locator('input[name="name"]').fill("line-cross")
            form.locator('select[name="kind"]').select_option("line")
            form.locator('input[name="when"]').fill("person")
            form.locator('input[name="actions"]').fill("notify:hook")
            form.locator('button[type="submit"]').click()
            page.wait_for_function(
                "() => (document.querySelector('[data-rules-list]').innerText || '').includes('line-cross')",
                timeout=8000,
            )
            assert any(rule.name == "line-cross" for rule in context.config.rules)
            browser.close()
    finally:
        close_env(context, server)
