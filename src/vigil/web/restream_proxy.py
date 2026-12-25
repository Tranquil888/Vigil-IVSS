"""Authenticated same-origin proxy for the loopback go2rtc sidecar.

The sidecar never listens on a LAN interface. Remote browsers talk only to
Vigil's authenticated web server; this module forwards an allowlisted subset
of go2rtc HTTP endpoints and WebSocket signaling to
``127.0.0.1:<restream.api_port>`` after stripping hop-by-hop headers and
cookies.
"""

from __future__ import annotations

import http.client
import select
import socket
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Optional
from urllib.parse import parse_qs, unquote, urlencode, urlsplit

HOP_HEADERS = frozenset(
    {
        "connection",
        "keep-alive",
        "proxy-authenticate",
        "proxy-authorization",
        "te",
        "trailer",
        "trailers",
        "transfer-encoding",
        "upgrade",
        "proxy-connection",
    }
)
# Request headers that are safe and useful for playback/signaling.
REQUEST_ALLOWLIST = frozenset(
    {
        "accept",
        "accept-language",
        "content-type",
        "if-range",
        "range",
        "user-agent",
    }
)
WEBSOCKET_REQUEST_HEADERS = frozenset(
    {
        "sec-websocket-key",
        "sec-websocket-version",
        "sec-websocket-protocol",
        "sec-websocket-extensions",
    }
)
WEBSOCKET_RESPONSE_HEADERS = frozenset(
    {
        "upgrade",
        "connection",
        "sec-websocket-accept",
        "sec-websocket-protocol",
        "sec-websocket-extensions",
    }
)
# Response headers that are safe to relay to the browser.
RESPONSE_ALLOWLIST = frozenset(
    {
        "accept-ranges",
        "cache-control",
        "content-disposition",
        "content-encoding",
        "content-language",
        "content-range",
        "expires",
        "last-modified",
        "x-upstream",
    }
)
STATIC_ASSETS = frozenset(
    {
        "favicon.ico",
        "video-rtc.js",
        "video-stream.js",
        "video-rtc.css",
        "video-stream.css",
    }
)
BLOCKED_API_PREFIXES = (
    "/api/config",
    "/api/restart",
    "/api/exec",
    "/api/logs",
    "/api/discovery",
)
ALLOWED_METHODS = frozenset({"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"})
MAX_PROXY_BODY = 8 * 1024 * 1024


class ProxyError(RuntimeError):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = int(status)
        self.message = str(message)


@dataclass
class ProxyResult:
    status: int
    content_type: str
    headers: Dict[str, str] = field(default_factory=dict)
    stream: Optional[Callable[[Any, bool], None]] = None


def _origin_netloc(value: str) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    try:
        parsed = urlsplit(text)
    except ValueError:
        return ""
    if not parsed.netloc:
        return ""
    return parsed.netloc.rsplit("@", 1)[-1].lower()


def _check_same_origin(headers: Dict[str, str]) -> None:
    host = str(headers.get("host") or "").strip().lower()
    if not host:
        raise ProxyError(400, "Host header is required")
    origin = headers.get("origin")
    if origin:
        if _origin_netloc(str(origin)) != host:
            raise ProxyError(403, "cross-origin restream request refused")
    referer = headers.get("referer")
    if referer:
        if _origin_netloc(str(referer)) != host:
            raise ProxyError(403, "cross-origin restream referer refused")
    fetch_site = str(headers.get("sec-fetch-site") or "").strip().lower()
    if fetch_site in ("cross-site",):
        raise ProxyError(403, "cross-site restream request refused")


def _safe_relative_path(rest: str) -> str:
    raw = str(rest or "")
    if not raw or "\x00" in raw or "\\" in raw:
        raise ProxyError(400, "invalid restream path")
    decoded_once = raw
    for _ in range(2):
        decoded_once = unquote(decoded_once)
        if "\x00" in decoded_once or "\\" in decoded_once:
            raise ProxyError(400, "invalid restream path")
    if ".." in decoded_once or decoded_once.startswith("/") or "://" in decoded_once:
        raise ProxyError(400, "restream path traversal or absolute URL refused")
    return decoded_once


def _upstream_target(camera_id: str, rest: str, query_string: str) -> str:
    safe = _safe_relative_path(rest)
    if safe == "stream.html":
        params = parse_qs(query_string, keep_blank_values=True)
        params["src"] = [str(camera_id)]
        query = urlencode(params, doseq=True)
        return "/stream.html" + ("?" + query if query else "")
    if safe in STATIC_ASSETS:
        return "/" + safe
    if safe.startswith("proxy/"):
        upstream_path = "/" + safe[len("proxy/") :]
    elif safe.startswith("api/"):
        upstream_path = "/" + safe
    else:
        raise ProxyError(404, "restream path is not available")
    lowered = upstream_path.lower()
    if any(lowered.startswith(prefix) for prefix in BLOCKED_API_PREFIXES):
        raise ProxyError(403, "restream endpoint is not exposed")
    if ".." in upstream_path or "//" in upstream_path:
        raise ProxyError(400, "invalid restream upstream path")
    if not upstream_path.startswith("/api/"):
        # Only /api/ (plus explicit static assets and stream.html above) is
        # proxied through the /proxy/ alias.
        raise ProxyError(404, "restream path is not available")
    if query_string:
        return upstream_path + "?" + query_string
    return upstream_path


def _is_websocket_upgrade(headers: Dict[str, str]) -> bool:
    return (
        str(headers.get("upgrade") or "").strip().lower() == "websocket"
        and "upgrade" in str(headers.get("connection") or "").lower()
    )


def _proxy_websocket(
    *,
    camera_id: str,
    rest: str,
    query_string: str,
    headers: Dict[str, str],
    api_port: int,
) -> ProxyResult:
    key = str(headers.get("sec-websocket-key") or "").strip()
    if not key:
        raise ProxyError(400, "WebSocket key is required")
    target = _upstream_target(camera_id, rest, query_string)
    try:
        upstream = socket.create_connection(
            ("127.0.0.1", int(api_port)), timeout=10.0
        )
    except Exception as err:
        raise ProxyError(502, "restream upstream unavailable: %s" % err)
    try:
        lines = [
            "GET %s HTTP/1.1" % target,
            "Host: 127.0.0.1:%d" % int(api_port),
            "Upgrade: websocket",
            "Connection: Upgrade",
            "Sec-WebSocket-Key: %s" % key,
            "Sec-WebSocket-Version: %s"
            % (str(headers.get("sec-websocket-version") or "13").strip()),
        ]
        for name in ("sec-websocket-protocol", "sec-websocket-extensions"):
            value = str(headers.get(name) or "").strip()
            if value:
                lines.append("%s: %s" % (name.title(), value))
        user_agent = str(headers.get("user-agent") or "").strip()
        if user_agent:
            lines.append("User-Agent: %s" % user_agent)
        upstream.sendall(("\r\n".join(lines) + "\r\n\r\n").encode("latin-1"))

        buffer = b""
        while b"\r\n\r\n" not in buffer:
            chunk = upstream.recv(4096)
            if not chunk:
                raise ProxyError(502, "restream WebSocket upstream closed during handshake")
            buffer += chunk
            if len(buffer) > 64 * 1024:
                raise ProxyError(502, "restream WebSocket upstream handshake is too large")
        head, _, leftover = buffer.partition(b"\r\n\r\n")
        head_lines = head.decode("latin-1", "replace").split("\r\n")
        try:
            status = int(head_lines[0].split()[1])
        except Exception as err:
            raise ProxyError(502, "restream WebSocket upstream returned an invalid handshake") from err
        if status != 101:
            if status >= 500:
                raise ProxyError(502, "restream WebSocket upstream returned HTTP %d" % status)
            raise ProxyError(status, "restream WebSocket upstream refused upgrade")
        response_headers: Dict[str, str] = {}
        for line in head_lines[1:]:
            name, sep, value = line.partition(":")
            if not sep:
                continue
            lowered = name.strip().lower()
            if lowered in WEBSOCKET_RESPONSE_HEADERS:
                response_headers[name.strip()] = value.strip()
        if "upgrade" not in {key.lower() for key in response_headers}:
            response_headers["Upgrade"] = "websocket"
        if "connection" not in {key.lower() for key in response_headers}:
            response_headers["Connection"] = "Upgrade"
    except ProxyError:
        try:
            upstream.close()
        except OSError:
            pass
        raise
    except Exception as err:
        try:
            upstream.close()
        except OSError:
            pass
        raise ProxyError(502, "restream WebSocket upstream failed: %s" % err)

    upstream.settimeout(None)

    def relay(handler: Any, head_only: bool) -> None:
        client = handler.connection
        try:
            if leftover and not head_only:
                client.sendall(leftover)
            while True:
                readable, _, _ = select.select([client, upstream], [], [], 0.5)
                if not readable:
                    continue
                for source in readable:
                    data = source.recv(65536)
                    if not data:
                        return
                    destination = upstream if source is client else client
                    destination.sendall(data)
        except (OSError, ValueError):
            pass
        finally:
            try:
                upstream.close()
            except OSError:
                pass

    return ProxyResult(
        status=101,
        content_type="",
        headers=response_headers,
        stream=relay,
    )


def proxy_request(
    *,
    method: str,
    camera_id: str,
    rest: str,
    query_string: str,
    headers: Dict[str, str],
    body: bytes,
    api_port: int,
) -> ProxyResult:
    method = str(method or "GET").upper()
    if method not in ALLOWED_METHODS:
        raise ProxyError(405, "method not allowed")
    if len(body or b"") > MAX_PROXY_BODY:
        raise ProxyError(413, "restream request body is too large")
    _check_same_origin(headers)
    if _is_websocket_upgrade(headers):
        if method != "GET":
            raise ProxyError(405, "WebSocket upgrade requires GET")
        return _proxy_websocket(
            camera_id=camera_id,
            rest=rest,
            query_string=query_string,
            headers=headers,
            api_port=api_port,
        )
    target = _upstream_target(camera_id, rest, query_string)
    upstream_headers = {
        key: value
        for key, value in (headers or {}).items()
        if str(key).lower() in REQUEST_ALLOWLIST
    }
    upstream_headers["Host"] = "127.0.0.1:%d" % int(api_port)
    upstream_headers["Connection"] = "close"
    upstream_headers["Accept-Encoding"] = "identity"
    if body:
        upstream_headers["Content-Length"] = str(len(body))
    connection = http.client.HTTPConnection("127.0.0.1", int(api_port), timeout=10.0)
    try:
        connection.request(method, target, body=body if body else None, headers=upstream_headers)
        response = connection.getresponse()
    except Exception as err:
        connection.close()
        raise ProxyError(502, "restream upstream unavailable: %s" % err)
    status = int(response.status)
    if status >= 500 or status == 101:
        try:
            response.close()
            connection.close()
        except Exception:
            pass
        raise ProxyError(502, "restream upstream returned HTTP %d" % status)
    response_headers: Dict[str, str] = {}
    content_type = "application/octet-stream"
    for key, value in response.getheaders():
        lowered = str(key).lower()
        if lowered == "content-type":
            content_type = str(value)
        elif lowered in RESPONSE_ALLOWLIST and lowered not in HOP_HEADERS:
            response_headers[str(key)] = str(value)
        # Set-Cookie, Server, Date, Content-Length and hop-by-hop headers are
        # intentionally never relayed from the sidecar.

    def relay(handler: Any, head_only: bool) -> None:
        try:
            if not head_only and status not in (204, 304):
                reader = getattr(response, "read1", response.read)
                while True:
                    chunk = reader(65536)
                    if not chunk:
                        break
                    handler.wfile.write(chunk)
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            try:
                response.close()
            except Exception:
                pass
            try:
                connection.close()
            except Exception:
                pass

    return ProxyResult(
        status=status,
        content_type=content_type,
        headers=response_headers,
        stream=relay,
    )
