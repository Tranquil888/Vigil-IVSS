"""Host-header validation against DNS rebinding for non-loopback listeners."""

from __future__ import annotations

from tests.web.test_web_competitive import Client, close_env, make_env, setup_admin


def _host_client(server, host):
    client = Client("127.0.0.1", server.port)
    client.default_host = host
    return client


def test_non_loopback_rejects_unlisted_host_and_allows_configured(tmp_path):
    client, context, server, cfg, config_path = make_env(
        tmp_path,
        api={
            "enabled": True,
            "listen": "0.0.0.0:8080",
            "allowed_hosts": ["vigil.lan"],
        },
    )
    try:
        # Loopback Host names remain usable for local setup and health checks.
        status, _, body = client.get("/api/health", headers={"Host": "127.0.0.1"})
        assert status == 200
        assert b"ok" in body

        bad = _host_client(server, "evil.test")
        status, _, _ = bad.get("/api/health", headers={"Host": "evil.test"})
        assert status == 400
        status, _, _ = bad.get("/login", headers={"Host": "evil.test:8080"})
        assert status == 400

        allowed = _host_client(server, "vigil.lan")
        status, _, _ = allowed.get("/api/health", headers={"Host": "vigil.lan:8080"})
        assert status == 200
        status, _, _ = allowed.get("/setup", headers={"Host": "vigil.lan"})
        assert status == 200

        ip_client = _host_client(server, "192.168.1.20")
        status, _, _ = ip_client.get(
            "/api/health", headers={"Host": "192.168.1.20:8080"}
        )
        assert status == 200

        # Authorized admin login still works through an allowed hostname.
        setup_admin(client)
        status, _, _ = client.get("/api/health", headers={"Host": "127.0.0.1"})
        assert status == 200
    finally:
        close_env(context, server)


def test_loopback_default_preserves_behavior_and_specific_listen_host(tmp_path):
    client, context, server, cfg, config_path = make_env(tmp_path)
    try:
        # Empty allowed_hosts on loopback preserves the historical behavior.
        status, _, _ = client.get("/api/health", headers={"Host": "evil.test"})
        assert status == 200
    finally:
        close_env(context, server)

    client, context, server, cfg, config_path = make_env(
        tmp_path / "lan",
        api={
            "enabled": True,
            "listen": "192.168.1.20:8080",
            "allowed_hosts": [],
        },
    )
    try:
        status, _, _ = client.get("/api/health", headers={"Host": "192.168.1.20:8080"})
        assert status == 200
        status, _, _ = client.get("/api/health", headers={"Host": "evil.test"})
        assert status == 400
    finally:
        close_env(context, server)
