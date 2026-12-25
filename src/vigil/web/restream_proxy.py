"""Authenticated same-origin HTTP proxy for the loopback go2rtc sidecar.

The sidecar never listens on a LAN interface. Remote browsers talk only to
Vigil's authenticated web server; this module forwards an allowlisted subset
of go2rtc HTTP endpoints to ``127.0.0.1:<restream.api_port>`` after stripping
hop-by-hop headers and cookies.
"""

from __future__ import annotations

import http.client
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Optional
from urllib.parse import parse_qs, urlencode, urlsplit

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
    from urllib.parse import unquote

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
    if str(headers.get("upgrade") or "").lower() == "websocket":
        # A plain HTTP handler cannot safely half-close and tunnel a 101
        # socket upgrade. Report this honestly; direct media/HTTPS reverse
        # proxy guidance is documented, while MJPEG works through Vigil.
        raise ProxyError(501, "WebSocket upgrade is not supported through this proxy; use MJPEG fallback or an HTTPS reverse proxy for go2rtc")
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
