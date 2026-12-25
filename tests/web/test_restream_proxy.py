"""Authenticated same-origin proxy in front of the optional go2rtc sidecar."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlencode

from tests.web.test_web_competitive import Client, close_env, make_env, setup_admin
from vigil.video.restream import Go2RtcManager


class _Upstream(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    seen = []

    def log_message(self, *args):
        pass

    def _reply(self, status, body, content_type="text/plain"):
        payload = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Set-Cookie", "sidecar=should-not-pass")
        self.send_header("X-Upstream", "yes")
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self):
        type(self).seen.append(("GET", self.path, dict(self.headers)))
        if self.path.startswith("/api/ws"):
            key = self.headers.get("Sec-WebSocket-Key", "")
            import base64
            import hashlib

            accept = base64.b64encode(
                hashlib.sha1(
                    (
                        key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
                    ).encode("ascii")
                ).digest()
            ).decode("ascii")
            self.send_response(101)
            self.send_header("Upgrade", "websocket")
            self.send_header("Connection", "Upgrade")
            self.send_header("Sec-WebSocket-Accept", accept)
            self.send_header("Set-Cookie", "sidecar=should-not-pass")
            self.end_headers()
            self.wfile.flush()
            self.connection.settimeout(2.0)
            try:
                while True:
                    data = self.connection.recv(4096)
                    if not data:
                        break
                    self.connection.sendall(b"echo:" + data)
            except OSError:
                pass
            self.close_connection = True
        elif self.path.startswith("/api/fail"):
            self._reply(500, "upstream exploded")
        elif self.path.startswith("/api/ping"):
            self._reply(200, json.dumps({"pong": True, "path": self.path}), "application/json")
        elif self.path.startswith("/stream.html"):
            self._reply(200, "<html>go2rtc stream page</html>", "text/html")
        else:
            self._reply(404, "no such upstream route")

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        body = self.rfile.read(length).decode("utf-8", "replace")
        type(self).seen.append(("POST", self.path, dict(self.headers), body))
        self._reply(200, "posted:" + body, "text/plain")


def _fake_process():
    class Process:
        pid = 99
        returncode = None

        def poll(self):
            return None

        def terminate(self):
            self.returncode = 0

        def wait(self, timeout=None):
            return 0

        def kill(self):
            self.returncode = 0

    return Process()


def _setup(tmp_path):
    upstream = ThreadingHTTPServer(("127.0.0.1", 0), _Upstream)
    upstream.daemon_threads = True
    thread = threading.Thread(target=upstream.serve_forever, daemon=True)
    thread.start()
    _Upstream.seen = []
    port = upstream.server_address[1]
    client, context, server, cfg, config_path = make_env(
        tmp_path,
        cameras=[
            {
                "id": "front",
                "name": "Front",
                "source": "rtsp://192.168.1.10/sub",
            }
        ],
        restream={
            "enabled": True,
            "api_port": port,
            "rtsp_port": 18554,
            "webrtc_port": 18555,
        },
    )
    manager = Go2RtcManager(
        cfg,
        context.data_path,
        popen_factory=lambda *a, **k: _fake_process(),
        binary_finder=lambda _cfg: "/fake/go2rtc",
    )
    manager.start()
    context.restream = manager
    return client, context, server, cfg, config_path, manager, upstream, port


def test_stream_url_is_relative_vigil_proxy_not_loopback(tmp_path):
    client, context, server, cfg, config_path, manager, upstream, port = _setup(tmp_path)
    try:
        setup_admin(client)
        endpoint = manager.camera_endpoint("front")
        assert endpoint["available"] is True
        assert endpoint["mode"] == "go2rtc"
        assert endpoint["stream_page_local"].startswith("/restream/front/stream.html")
        assert "127.0.0.1" not in json.dumps(endpoint)
        status, _, body = client.get("/api/cameras/front/restream")
        assert status == 200
        payload = json.loads(body)
        assert payload["stream_page_local"].startswith("/restream/front/stream.html")
        assert b"127.0.0.1" not in body
        # The live page exposes the relative same-origin link, not loopback.
        page = client.get("/live")[2].decode("utf-8")
        assert "/restream/front/stream.html" in page
        assert "127.0.0.1:" not in page
    finally:
        manager.stop()
        upstream.shutdown()
        upstream.server_close()
        close_env(context, server)


def test_restream_proxy_requires_auth_and_live_permission(tmp_path):
    client, context, server, cfg, config_path, manager, upstream, port = _setup(tmp_path)
    try:
        csrf = setup_admin(client)
        anonymous = Client("127.0.0.1", server.port)
        status, _, _ = anonymous.get("/restream/front/stream.html")
        assert status in (302, 401)
        status, _, _ = anonymous.post(
            "/restream/front/api/ping", json_body={}
        )
        assert status in (302, 401)

        status, _, body = client.get("/restream/front/stream.html")
        assert status == 200, body
        assert b"go2rtc stream page" in body
        # src is pinned to the routed camera; caller cannot point elsewhere.
        assert _Upstream.seen[-1][1] == "/stream.html?src=front"

        # Viewer with live.view can use the proxy; disabled users cannot.
        viewer_id = context.auth_store.create_user("viewer-r", "password123", "viewer")
        session = context.auth_store.create_session(viewer_id)
        viewer = Client("127.0.0.1", server.port)
        viewer.cookies["vigil_session"] = session["token"]
        viewer.cookies["vigil_csrf"] = session["csrf_token"]
        assert viewer.get("/restream/front/stream.html")[0] == 200
        context.auth_store.set_enabled(viewer_id, False)
        assert viewer.get("/restream/front/stream.html")[0] in (302, 401, 403)

        # Traversal and absolute upstream URLs are rejected before networking.
        before = len(_Upstream.seen)
        for bad in (
            "/restream/front/proxy/../api/ping",
            "/restream/front/proxy/..%2Fapi%2Fping",
            "/restream/front/proxy/http%3A%2F%2Fevil.test%2F",
            "/restream/front/proxy/%2e%2e/%2e%2e/api/ping",
        ):
            status, _, _ = client.get(bad)
            assert status in (400, 403, 404), (bad, status)
        assert len(_Upstream.seen) == before

        # Same-origin check for mutating calls with an evil Origin.
        status, _, _ = client.post(
            "/restream/front/api/ping",
            json_body={"hello": "world"},
            headers={"X-CSRF-Token": csrf, "Origin": "https://evil.test"},
        )
        assert status == 403
    finally:
        manager.stop()
        upstream.shutdown()
        upstream.server_close()
        close_env(context, server)


def test_proxy_preserves_same_origin_and_filters_hop_headers(tmp_path):
    client, context, server, cfg, config_path, manager, upstream, port = _setup(tmp_path)
    try:
        csrf = setup_admin(client)
        host = "127.0.0.1:%d" % server.port
        client.cookies["other"] = "1"
        status, headers, body = client.get(
            "/restream/front/api/ping?src=front&x=1",
            headers={
                "X-Forwarded-For": "203.0.113.9",
                "Via": "1.1 attacker",
                "X-Custom": "kept?",
            },
        )
        assert status == 200, body
        data = json.loads(body)
        assert data == {"pong": True, "path": "/api/ping?src=front&x=1"}
        seen = _Upstream.seen[-1]
        upstream_headers = {key.lower(): value for key, value in seen[2].items()}
        assert upstream_headers.get("cookie") is None or "vigil_session" not in upstream_headers.get("cookie", "")
        assert "x-forwarded-for" not in upstream_headers
        assert "via" not in upstream_headers
        assert upstream_headers.get("host") == "127.0.0.1:%d" % port
        response_headers = {key.lower(): value for key, value in headers}
        assert "set-cookie" not in response_headers or "sidecar=" not in response_headers.get("set-cookie", "")
        assert response_headers.get("x-upstream") in (None, "yes")

        # /proxy/<path> route maps to the same loopback upstream.
        status, _, body = client.get("/restream/front/proxy/api/ping?from=proxy")
        assert status == 200
        assert json.loads(body)["path"] == "/api/ping?from=proxy"

        # POST body is forwarded and CSRF still enforced for sessions.
        status, _, _ = client.post(
            "/restream/front/api/ping",
            json_body={"a": 1},
            headers={"X-CSRF-Token": csrf, "Origin": "http://" + host},
        )
        assert status == 200
        assert _Upstream.seen[-1][3] == '{"a": 1}'
        status, _, _ = client.post(
            "/restream/front/api/ping",
            json_body={"a": 2},
        )
        assert status == 403

        # Upstream 5xx is mapped honestly to 502 rather than pretending success.
        status, _, _ = client.get("/restream/front/api/fail")
        assert status == 502
    finally:
        manager.stop()
        upstream.shutdown()
        upstream.server_close()
        close_env(context, server)


def test_restream_proxy_tunnels_websocket_and_strips_sidecar_cookie(tmp_path):
    import base64
    import os
    import socket

    client, context, server, cfg, config_path, manager, upstream, port = _setup(tmp_path)
    try:
        setup_admin(client)
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        sock = socket.create_connection(("127.0.0.1", server.port), timeout=5)
        sock.settimeout(5)
        try:
            request = (
                "GET /restream/front/api/ws?src=front HTTP/1.1\r\n"
                "Host: 127.0.0.1:%d\r\n"
                "Origin: http://127.0.0.1:%d\r\n"
                "Upgrade: websocket\r\n"
                "Connection: Upgrade\r\n"
                "Sec-WebSocket-Key: %s\r\n"
                "Sec-WebSocket-Version: 13\r\n"
                "Cookie: vigil_session=%s; vigil_csrf=%s\r\n\r\n"
                % (
                    server.port,
                    server.port,
                    key,
                    client.cookies["vigil_session"],
                    client.cookies["vigil_csrf"],
                )
            )
            sock.sendall(request.encode("ascii"))
            raw = b""
            while b"\r\n\r\n" not in raw:
                chunk = sock.recv(4096)
                assert chunk
                raw += chunk
            head = raw.split(b"\r\n\r\n", 1)[0].decode("latin-1")
            assert head.startswith("HTTP/1.1 101"), head
            lowered = head.lower()
            assert "upgrade: websocket" in lowered
            assert "sec-websocket-accept:" in lowered
            assert "set-cookie" not in lowered
            sock.sendall(b"hello")
            echoed = b""
            while len(echoed) < len(b"echo:hello"):
                echoed += sock.recv(4096)
            assert echoed == b"echo:hello"
        finally:
            sock.close()
        assert _Upstream.seen[-1][0] == "GET"
        assert _Upstream.seen[-1][1] == "/api/ws?src=front"

        # Cross-origin WebSocket upgrade is rejected before reaching upstream.
        before = len(_Upstream.seen)
        sock = socket.create_connection(("127.0.0.1", server.port), timeout=5)
        try:
            sock.sendall(
                (
                    "GET /restream/front/api/ws?src=front HTTP/1.1\r\n"
                    "Host: 127.0.0.1:%d\r\n"
                    "Origin: http://evil.test\r\n"
                    "Upgrade: websocket\r\n"
                    "Connection: Upgrade\r\n"
                    "Sec-WebSocket-Key: %s\r\n"
                    "Sec-WebSocket-Version: 13\r\n"
                    "Cookie: vigil_session=%s; vigil_csrf=%s\r\n\r\n"
                    % (
                        server.port,
                        key,
                        client.cookies["vigil_session"],
                        client.cookies["vigil_csrf"],
                    )
                ).encode("ascii")
            )
            status_line = sock.recv(4096).decode("latin-1")
            assert " 403 " in status_line, status_line
        finally:
            sock.close()
        assert len(_Upstream.seen) == before
    finally:
        manager.stop()
        upstream.shutdown()
        upstream.server_close()
        close_env(context, server)
