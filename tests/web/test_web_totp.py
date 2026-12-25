"""Web login with TOTP, recovery codes and enrollment endpoints."""

from __future__ import annotations

import json
import time

from tests.web.test_web_competitive import Client, close_env, make_env, setup_admin
from vigil.storage.auth import totp_code


def test_totp_enrollment_api_and_login_second_factor(tmp_path):
    client, context, server, cfg, config_path = make_env(tmp_path)
    try:
        csrf = setup_admin(client)
        status, _, _ = client.post(
            "/api/auth/totp/setup",
            json_body={"user_id": "not-an-integer"},
            headers={"X-CSRF-Token": csrf},
        )
        assert status == 400
        status, _, body = client.post(
            "/api/auth/totp/setup", json_body={}, headers={"X-CSRF-Token": csrf}
        )
        assert status == 200, body
        setup = json.loads(body)
        secret = setup["secret"]
        assert setup["otpauth_uri"].startswith("otpauth://totp/")
        # Pending enrollment does not enable 2FA yet.
        assert context.auth_store.totp_status(1)["enabled"] is False

        status, _, body = client.post(
            "/api/auth/totp/confirm",
            json_body={"code": "000000"},
            headers={"X-CSRF-Token": csrf},
        )
        assert status == 400
        code = totp_code(secret, time.time())
        status, _, body = client.post(
            "/api/auth/totp/confirm",
            json_body={"code": code},
            headers={"X-CSRF-Token": csrf},
        )
        assert status == 200, body
        recovery = json.loads(body)["recovery_codes"]
        assert len(recovery) == 8
        assert context.auth_store.totp_status(1)["enabled"] is True

        # Fresh client: password alone yields a second-factor prompt, not a session.
        browser = Client("127.0.0.1", server.port)
        status, _, body = browser.get("/login")
        assert status == 200
        login_csrf = browser.cookies["vigil_csrf"]
        status, _, body = browser.post(
            "/login",
            form={
                "_csrf": login_csrf,
                "username": "admin",
                "password": "password123",
            },
        )
        assert status == 401
        assert b"totp_code" in body
        assert browser.cookies.get("vigil_session") is None

        # Wrong code is rejected and counted as a failure.
        status, _, _ = browser.post(
            "/login",
            form={
                "_csrf": browser.cookies["vigil_csrf"],
                "username": "admin",
                "password": "password123",
                "totp_code": "999999",
            },
        )
        assert status == 401
        assert browser.cookies.get("vigil_session") is None

        fresh_code = totp_code(secret, time.time())
        status, _, _ = browser.post(
            "/login",
            form={
                "_csrf": browser.cookies["vigil_csrf"],
                "username": "admin",
                "password": "password123",
                "totp_code": fresh_code,
            },
        )
        assert status == 303
        assert browser.cookies.get("vigil_session")
        # Same code replay cannot start another session.
        again = Client("127.0.0.1", server.port)
        again.get("/login")
        status, _, _ = again.post(
            "/login",
            form={
                "_csrf": again.cookies["vigil_csrf"],
                "username": "admin",
                "password": "password123",
                "totp_code": fresh_code,
            },
        )
        assert status == 401

        # Recovery code works once, then fails.
        third = Client("127.0.0.1", server.port)
        third.get("/login")
        status, _, _ = third.post(
            "/login",
            form={
                "_csrf": third.cookies["vigil_csrf"],
                "username": "admin",
                "password": "password123",
                "totp_code": recovery[0],
            },
        )
        assert status == 303
        fourth = Client("127.0.0.1", server.port)
        fourth.get("/login")
        status, _, _ = fourth.post(
            "/login",
            form={
                "_csrf": fourth.cookies["vigil_csrf"],
                "username": "admin",
                "password": "password123",
                "totp_code": recovery[0],
            },
        )
        assert status == 401
        assert "secret" not in json.dumps(context.audit_store.list(limit=100)).lower()
    finally:
        close_env(context, server)
