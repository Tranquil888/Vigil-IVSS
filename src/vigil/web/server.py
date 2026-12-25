"""Local web/API server built on the Python standard library.

The server runs on its own thread and only reads LatestFrame, the DB read
connection, and indexed recording files. Model calls and capture never happen
here. Authentication, CSRF, RBAC, audit and input limits are enforced in this
service layer, not just hidden in the UI.
"""

from __future__ import annotations

import copy
import csv
import datetime
import hmac
import html
import io
import ipaddress
import json
import logging
import re
import secrets
import shutil
import sqlite3
import ssl
import threading
import time
import traceback
from dataclasses import dataclass, field
from email.parser import BytesParser
from email.policy import default as email_policy
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import parse_qs, urlsplit

import cv2

from .. import __version__
from ..config.loader import ConfigError, default_config_path, load_config, save_config
from ..config.models import CameraConfig, VigilConfig
from ..core.records import EventRecord, EventType, Frame
from ..diagnostics import build_report
from ..export import csv_cell
from ..licenses import license_report, third_party_licenses_text
from ..paths import backups_dir, db_path, exports_dir, recordings_dir, snapshots_dir
from ..permissions import private_dir
from ..secrets import (
    SecretError,
    has_credentials,
    resolve_camera_sources,
    unresolved_channel_secrets,
)
from ..storage.audit import AuditStore
from ..storage.auth import AuthStore, has_permission
from ..storage.clusters import ClusterStore
from ..storage.recordings import RecordingStore, resolve_under
from ..telemetry.redaction import redact_text
from .auth import (
    LoginLimiter,
    clear_session_cookie_header,
    csrf_cookie_header,
    extract_bearer,
    parse_cookies,
    session_cookie_header,
)
from .media import (
    RangeError,
    attachment_header,
    iter_file_range,
    parse_range,
)
from .ui import escape, render_page, table

log = logging.getLogger(__name__)

MAX_JSON_DEPTH = 20
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
_STATIC_FILES = {
    "app.css": ("text/css; charset=utf-8", "app.css"),
    "app.js": ("application/javascript; charset=utf-8", "app.js"),
    "manifest.webmanifest": ("application/manifest+json; charset=utf-8", "manifest.webmanifest"),
    "sw.js": ("application/javascript; charset=utf-8", "sw.js"),
    "icon.svg": ("image/svg+xml", "icon.svg"),
}


class HTTPError(Exception):
    def __init__(self, status: int, message: str, headers: Optional[Dict[str, str]] = None):
        super().__init__(message)
        self.status = int(status)
        self.message = str(message)
        self.headers = headers or {}


@dataclass
class Response:
    status: int = 200
    body: Any = b""
    content_type: str = "text/html; charset=utf-8"
    headers: Dict[str, str] = field(default_factory=dict)
    cookies: List[str] = field(default_factory=list)
    file: Optional[Path] = None
    file_range: Optional[Tuple[int, int]] = None
    file_size: int = 0
    attachment: Optional[str] = None
    delete_after: bool = False
    stream: Optional[Callable[[Any, bool], None]] = None


@dataclass
class Request:
    method: str
    path: str
    query: Dict[str, List[str]]
    headers: Dict[str, str]
    body: bytes
    client_ip: str
    peer_ip: str
    scheme: str
    cookies: Dict[str, str]
    json_body: Any = None
    form: Dict[str, str] = field(default_factory=dict)
    files: Dict[str, List[Dict[str, Any]]] = field(default_factory=dict)
    principal: Optional[Dict[str, Any]] = None

    def query_one(self, name: str, default: Optional[str] = None) -> Optional[str]:
        values = self.query.get(name)
        return values[0] if values else default

    def json_dict(self) -> Dict[str, Any]:
        if isinstance(self.json_body, dict):
            return self.json_body
        if not self.json_body and not self.body:
            return {}
        if self.json_body is not None:
            raise HTTPError(400, "JSON body must be an object")
        return {}

    def input_value(self, name: str, default: Any = None) -> Any:
        if name in self.form:
            return self.form[name]
        data = self.json_body if isinstance(self.json_body, dict) else {}
        return data.get(name, default)


def _json_response(data: Any, status: int = 200) -> Response:
    return Response(
        status=status,
        body=json.dumps(data, default=str),
        content_type="application/json; charset=utf-8",
    )


def _redirect(location: str, status: int = 303) -> Response:
    return Response(status=status, body=b"", headers={"Location": location})


def _parse_time(value: Optional[str]) -> Optional[float]:
    if value is None or str(value).strip() == "":
        return None
    text = str(value).strip()
    try:
        return float(text)
    except ValueError:
        pass
    try:
        parsed = datetime.datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as err:
        raise HTTPError(400, "invalid time value: %s" % text) from err
    if parsed.tzinfo is None:
        return time.mktime(parsed.timetuple()) + parsed.microsecond / 1e6
    return parsed.timestamp()


def _is_loopback(ip: str) -> bool:
    try:
        address = ipaddress.ip_address(str(ip).split("%", 1)[0])
        if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
            return address.ipv4_mapped.is_loopback
        return address.is_loopback
    except ValueError:
        return False


def _safe_error(message: str) -> str:
    return redact_text(str(message))[:400]


def _bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    return str(value or "").strip().lower() in ("1", "true", "yes", "on")


MASKED_SECRET = "***"
_SECRET_FIELDS = (
    "secret",
    "smtp_password",
    "mqtt_password",
    "ntfy_token",
    "telegram_token",
)


_SENSITIVE_HEADER_HINTS = ("auth", "token", "key", "secret", "cookie")


def _mask_channel_dict(channel: Dict[str, Any]) -> None:
    for name in _SECRET_FIELDS:
        value = channel.get(name)
        if value and not str(value).startswith("vault:"):
            channel[name] = MASKED_SECRET
    for url_field in ("url", "ntfy_url"):
        value = channel.get(url_field)
        if isinstance(value, str) and value and not value.startswith("vault:"):
            channel[url_field] = redact_text(value)
    headers = channel.get("headers")
    if isinstance(headers, dict):
        for key in list(headers):
            value = headers[key]
            if (
                any(token in str(key).lower() for token in _SENSITIVE_HEADER_HINTS)
                and value
                and not str(value).startswith("vault:")
            ):
                headers[key] = MASKED_SECRET


def _mask_config_dict(data: Dict[str, Any]) -> Dict[str, Any]:
    masked = copy.deepcopy(data)
    api = masked.get("api")
    if isinstance(api, dict) and api.get("setup_token"):
        api["setup_token"] = MASKED_SECRET
    channels = (masked.get("notifications") or {}).get("channels") or []
    for channel in channels:
        if isinstance(channel, dict):
            _mask_channel_dict(channel)
    profiles = masked.get("profiles")
    if isinstance(profiles, dict):
        for profile in profiles.values():
            if not isinstance(profile, dict):
                continue
            section = profile.get("notifications")
            if not isinstance(section, dict):
                continue
            for channel in section.get("channels") or []:
                if isinstance(channel, dict):
                    _mask_channel_dict(channel)
    return masked


def _env_setup_token() -> str:
    import os

    value = os.environ.get("VIGIL__API__SETUP_TOKEN")
    if not value:
        return ""
    text = value.strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in ("'", '"'):
        # tomllib-style quoted TOML string in env.
        return text[1:-1]
    return value


def _channel_destination(channel) -> tuple:
    return (
        str(getattr(channel, "type", "") or ""),
        str(getattr(channel, "url", "") or ""),
        str(getattr(channel, "ntfy_url", "") or ""),
        str(getattr(channel, "smtp_host", "") or ""),
        str(getattr(channel, "mqtt_host", "") or ""),
    )


def _restore_config_secrets(candidate: VigilConfig, previous: VigilConfig) -> None:
    if candidate.api.setup_token == MASKED_SECRET:
        env_token = _env_setup_token()
        if previous.api.setup_token and previous.api.setup_token != env_token:
            candidate.api.setup_token = previous.api.setup_token
        else:
            # Never bake an environment-supplied setup token into the file.
            candidate.api.setup_token = ""
    old_channels = previous.notifications.channels
    for index, channel in enumerate(candidate.notifications.channels):
        old = None
        if channel.id:
            old = next((item for item in old_channels if item.id == channel.id), None)
        if old is None and index < len(old_channels):
            old = old_channels[index]
        if old is None:
            continue
        same_destination = _channel_destination(channel) == _channel_destination(old)
        for name in _SECRET_FIELDS:
            if getattr(channel, name) == MASKED_SECRET:
                # Reusing a stored secret after pointing a channel at a new
                # destination would leak it to that destination; require the
                # operator to re-enter the secret when the target changes.
                setattr(channel, name, getattr(old, name) if same_destination else "")
        for key, value in list(channel.headers.items()):
            if value == MASKED_SECRET:
                channel.headers[key] = old.headers[key] if (same_destination and key in old.headers) else ""


class WebApp:
    def __init__(
        self,
        context,
        config: VigilConfig,
        config_path: Optional[Path] = None,
    ) -> None:
        self.context = context
        self.config = config
        self.config_path = Path(config_path) if config_path else getattr(context, "config_path", None)
        self._lock = threading.Lock()
        self.stop_event = threading.Event()
        self._jpeg_cache_lock = threading.Lock()
        self._jpeg_cache: Dict[str, Tuple[Any, bytes]] = {}
        self._static_cache_lock = threading.Lock()
        self._static_cache: Dict[str, Tuple[float, bytes]] = {}
        self._limiter = LoginLimiter(
            threshold=config.auth.lockout_threshold,
            lockout_seconds=config.auth.lockout_seconds,
        )
        self._ip_limiter = LoginLimiter(
            threshold=max(20, int(config.auth.lockout_threshold) * 10),
            lockout_seconds=config.auth.lockout_seconds,
        )
        self._routes = self._build_routes()

    @property
    def auth_store(self) -> AuthStore:
        store = getattr(self.context, "auth_store", None)
        if store is None:
            store = AuthStore(self.context.database.engine)
            self.context.auth_store = store
        return store

    @property
    def audit_store(self) -> AuditStore:
        store = getattr(self.context, "audit_store", None)
        if store is None:
            store = AuditStore(self.context.database.engine)
            self.context.audit_store = store
        return store

    @property
    def cluster_store(self) -> ClusterStore:
        store = getattr(self.context, "cluster_store", None)
        if store is None:
            store = ClusterStore(self.context.database.engine)
            self.context.cluster_store = store
        return store

    @property
    def recording_store(self) -> RecordingStore:
        store = getattr(self.context, "recording_store", None)
        if store is None:
            store = RecordingStore(self.context.database.engine)
            self.context.recording_store = store
        return store

    # -- routing -------------------------------------------------------

    def _build_routes(self) -> List[Tuple[str, re.Pattern, Optional[str], Callable]]:
        routes: List[Tuple[str, str, Optional[str], Callable]] = [
            ("GET", r"/", None, self._page_home),
            ("GET", r"/live", "live.view", self._page_live),
            ("GET", r"/playback", "recordings.view", self._page_playback),
            ("GET", r"/events", "events.view", self._page_events),
            ("GET", r"/people", "people.view", self._page_people),
            ("GET", r"/cameras", "cameras.view", self._page_cameras),
            ("GET", r"/settings", "settings.view", self._page_settings),
            ("GET", r"/notifications", "notifications.view", self._page_notifications),
            ("GET", r"/diagnostics", "diagnostics.view", self._page_diagnostics),
            ("GET", r"/users", "users.manage", self._page_users),
            ("GET", r"/audit", "audit.view", self._page_audit),
            ("GET", r"/backup", "backup.manage", self._page_backup),
            ("GET", r"/licenses", None, self._page_licenses),
            ("POST", r"/logout", None, self._logout),
            ("GET", r"/api/auth/me", None, self._api_me),
            ("GET", r"/api/events", "events.view", self._api_events),
            ("POST", r"/api/events/delete", "events.delete", self._api_events_delete),
            ("GET", r"/api/events/export.csv", "events.export", self._api_events_export),
            ("GET", r"/api/events/(\d+)/clip", "recordings.export", self._api_event_clip),
            ("GET", r"/api/events/stream", "events.view", self._api_events_stream),
            ("GET", r"/api/calibration/report", "people.view", self._api_calibration_report),
            ("GET", r"/api/people", "people.view", self._api_people),
            ("POST", r"/api/people", "people.edit", self._api_people_create),
            ("GET", r"/api/people/(\d+)", "people.view", self._api_person),
            ("PATCH", r"/api/people/(\d+)", "people.edit", self._api_person_update),
            ("DELETE", r"/api/people/(\d+)", "people.delete", self._api_person_delete),
            ("POST", r"/api/people/(\d+)/photos", "people.edit", self._api_person_photo),
            ("GET", r"/api/clusters", "people.view", self._api_clusters),
            ("POST", r"/api/clusters/(\d+)/merge", "clusters.edit", self._api_cluster_merge),
            ("POST", r"/api/clusters/(\d+)/promote", "clusters.edit", self._api_cluster_promote),
            ("POST", r"/api/clusters/(\d+)/delete", "events.delete", self._api_cluster_delete),
            ("GET", r"/api/cameras", "cameras.view", self._api_cameras),
            ("POST", r"/api/cameras", "cameras.edit", self._api_camera_save),
            ("PUT", r"/api/cameras/([^/]+)", "cameras.edit", self._api_camera_save),
            ("DELETE", r"/api/cameras/([^/]+)", "cameras.edit", self._api_camera_delete),
            ("POST", r"/api/cameras/([^/]+)/test", "cameras.edit", self._api_camera_test),
            ("POST", r"/api/onvif/discover", "onvif.discover", self._api_onvif_discover),
            ("POST", r"/api/onvif/profiles", "onvif.discover", self._api_onvif_profiles),
            ("POST", r"/api/cameras/([^/]+)/ptz", "ptz.control", self._api_camera_ptz),
            ("GET", r"/api/recordings", "recordings.view", self._api_recordings),
            ("GET", r"/api/recordings/(\d+)", "recordings.view", self._api_recording),
            ("GET", r"/api/recordings/(\d+)/stream", "recordings.view", self._api_recording_stream),
            ("DELETE", r"/api/recordings/(\d+)", "recordings.delete", self._api_recording_delete),
            ("POST", r"/api/clips/export", "recordings.export", self._api_clip_export),
            ("GET", r"/api/snapshots/(\d+)", "events.view", self._api_snapshot),
            ("GET", r"/api/cameras/([^/]+)/snapshot.jpg", "live.view", self._api_snapshot_live),
            ("GET", r"/api/cameras/([^/]+)/live.mjpg", "live.view", self._api_live_mjpeg),
            ("GET", r"/api/cameras/([^/]+)/restream", "live.view", self._api_camera_restream),
            ("GET", r"/api/restream", "live.view", self._api_restream),
            ("GET", r"/api/notifications", "notifications.view", self._api_notifications),
            ("GET", r"/api/diagnostics", "diagnostics.view", self._api_diagnostics),
            ("GET", r"/api/metrics", "diagnostics.view", self._api_metrics),
            ("GET", r"/metrics", "diagnostics.view", self._api_metrics),
            ("GET", r"/api/sizing", "live.view", self._api_sizing),
            ("GET", r"/api/config", "settings.view", self._api_config_get),
            ("POST", r"/api/config", "settings.edit", self._api_config_save),
            ("POST", r"/api/config/validate", "settings.edit", self._api_config_validate),
            ("GET", r"/api/auth/users", "users.manage", self._api_users),
            ("POST", r"/api/auth/users", "users.manage", self._api_user_create),
            ("PATCH", r"/api/auth/users/(\d+)", "users.manage", self._api_user_update),
            ("DELETE", r"/api/auth/users/(\d+)", "users.manage", self._api_user_delete),
            ("GET", r"/api/auth/api-keys", "api.manage", self._api_keys),
            ("POST", r"/api/auth/api-keys", "api.manage", self._api_key_create),
            ("DELETE", r"/api/auth/api-keys/(\d+)", "api.manage", self._api_key_revoke),
            ("GET", r"/api/audit", "audit.view", self._api_audit),
            ("GET", r"/api/audit/export.csv", "audit.view", self._api_audit_export),
            ("GET", r"/api/backups", "backup.manage", self._api_backups),
            ("POST", r"/api/backups", "backup.manage", self._api_backup_create),
            ("GET", r"/api/backups/([^/]+)", "backup.manage", self._api_backup_download),
            ("POST", r"/api/backups/([^/]+)/restore", "backup.manage", self._api_backup_restore),
            ("GET", r"/licenses.json", None, lambda req, match, user: _json_response(license_report())),
        ]
        compiled = []
        for method, pattern, permission, handler in routes:
            compiled.append((method, re.compile(pattern), permission, handler))
        return compiled

    # -- request/response plumbing ------------------------------------

    def _read_body(self, handler: BaseHTTPRequestHandler) -> bytes:
        limit = int(self.config.api.max_body_bytes)
        header = handler.headers.get("Content-Length")
        if header is None:
            return b""
        try:
            length = int(header)
        except ValueError as err:
            raise HTTPError(400, "invalid Content-Length") from err
        if length < 0:
            raise HTTPError(400, "invalid Content-Length")
        if length > limit:
            raise HTTPError(413, "request body is too large")
        if length == 0:
            return b""
        return handler.rfile.read(length)

    def build_request(self, handler: BaseHTTPRequestHandler) -> Request:
        split = urlsplit(handler.path)
        raw_path = split.path or "/"
        if "\x00" in raw_path or "\\" in raw_path or ".." in raw_path.split("/"):
            raise HTTPError(400, "invalid path")
        path = raw_path
        if len(path) > 2048:
            raise HTTPError(414, "request path is too long")
        method = handler.command.upper()
        headers = {key.lower(): value for key, value in handler.headers.items()}
        transfer_encoding = headers.get("transfer-encoding", "").strip().lower()
        if transfer_encoding and transfer_encoding != "identity":
            raise HTTPError(400, "Transfer-Encoding is not supported")
        body = self._read_body(handler) if method not in ("GET", "HEAD") else b""
        cookies = parse_cookies(headers.get("cookie"))
        peer_ip = handler.client_address[0] if handler.client_address else ""
        client_ip = peer_ip
        if self.config.api.trust_proxy and headers.get("x-forwarded-for"):
            # A trusted reverse proxy appends the connecting address; taking
            # the right-most entry prevents client-controlled XFF spoofing.
            client_ip = headers["x-forwarded-for"].split(",")[-1].strip() or client_ip
        scheme = "https" if isinstance(getattr(handler, "connection", None), ssl.SSLSocket) else "http"
        if scheme == "http" and self.config.api.trust_proxy:
            proto = headers.get("x-forwarded-proto", "").split(",")[-1].strip().lower()
            if proto == "https":
                scheme = "https"
        request = Request(
            method=method,
            path=path,
            query=parse_qs(split.query, keep_blank_values=True),
            headers=headers,
            body=body,
            client_ip=client_ip,
            peer_ip=peer_ip,
            scheme=scheme,
            cookies=cookies,
        )
        if body and method not in SAFE_METHODS:
            content_type = headers.get("content-type", "")
            kind = content_type.split(";", 1)[0].strip().lower()
            if kind == "application/json":
                try:
                    request.json_body = json.loads(body.decode("utf-8"))
                except (ValueError, UnicodeDecodeError) as err:
                    raise HTTPError(400, "invalid JSON body") from err
            elif kind == "application/x-www-form-urlencoded":
                parsed = parse_qs(body.decode("utf-8", "replace"), keep_blank_values=True)
                request.form = {
                    key: values[-1] for key, values in parsed.items() if values
                }
            elif kind == "multipart/form-data":
                self._parse_multipart(request, content_type)
        return request

    def _parse_multipart(self, request: Request, content_type: str) -> None:
        try:
            message = BytesParser(policy=email_policy).parsebytes(
                ("Content-Type: %s\r\nMIME-Version: 1.0\r\n\r\n" % content_type).encode(
                    "utf-8"
                )
                + request.body
            )
        except Exception as err:
            raise HTTPError(400, "invalid multipart body") from err
        if not message.is_multipart():
            raise HTTPError(400, "invalid multipart body")
        for part in message.iter_parts():
            name = part.get_param("name", header="content-disposition")
            if not name:
                continue
            filename = part.get_filename()
            payload = part.get_payload(decode=True) or b""
            if filename:
                request.files.setdefault(str(name), []).append(
                    {
                        "filename": str(filename),
                        "content_type": part.get_content_type(),
                        "data": payload,
                    }
                )
            else:
                charset = part.get_content_charset() or "utf-8"
                request.form[str(name)] = payload.decode(charset, "replace")

    def _principal(self, request: Request) -> Optional[Dict[str, Any]]:
        if not self.config.auth.enabled:
            return {
                "kind": "anonymous",
                "user": {"id": 0, "username": "local", "role": "admin"},
                "role": "admin",
                "csrf": "",
                "scopes": [],
                "username": "local",
            }
        session_token = request.cookies.get("vigil_session")
        if session_token:
            found = self.auth_store.session(session_token)
            if found is not None:
                return {
                    "kind": "session",
                    "user": found,
                    "role": found["role"],
                    "csrf": found["csrf_token"],
                    "scopes": [],
                    "username": found["username"],
                    "token": session_token,
                }
        bearer = extract_bearer(request.headers.get("authorization"))
        if bearer:
            key = self.auth_store.api_key(bearer)
            if key is not None:
                return {
                    "kind": "api",
                    "user": {"id": 0, "username": key["name"], "role": key["role"]},
                    "role": key["role"],
                    "csrf": "",
                    "scopes": key.get("scopes") or [],
                    "username": key["name"],
                    "key": key,
                }
        return None

    @staticmethod
    def _allowed(principal: Dict[str, Any], permission: Optional[str]) -> bool:
        if permission is None:
            return principal is not None
        if permission == "authenticated":
            return principal is not None
        role = principal.get("role", "")
        if not has_permission(role, permission):
            return False
        if principal.get("kind") == "api":
            scopes = principal.get("scopes") or []
            if scopes and "*" not in scopes and permission not in scopes:
                return False
        return True

    def _check_csrf(self, request: Request, principal: Dict[str, Any]) -> None:
        if request.method in SAFE_METHODS or principal.get("kind") != "session":
            return
        supplied = request.headers.get("x-csrf-token") or request.form.get("_csrf")
        if not supplied and isinstance(request.json_body, dict):
            supplied = request.json_body.get("_csrf")
        expected = principal.get("csrf") or ""
        if not expected or not supplied or not hmac.compare_digest(str(supplied), str(expected)):
            raise HTTPError(403, "CSRF token is missing or invalid")

    def _audit(
        self,
        request: Request,
        action: str,
        target: str = "",
        detail: Optional[Any] = None,
    ) -> None:
        principal = request.principal or {}
        user = principal.get("user") or {}
        try:
            self.audit_store.record(
                action,
                target,
                detail,
                username=principal.get("username") or user.get("username"),
                user_id=(user.get("id") if user.get("id") else None),
                ip=request.client_ip,
            )
        except Exception:
            log.exception("audit write failed", extra={"event": "audit.write_failed"})

    def _csrf_cookie(self, token: str, request: Optional[Request] = None) -> str:
        secure = bool(self.config.api.tls_cert) or (
            request is not None and request.scheme == "https"
        )
        return csrf_cookie_header(token, secure=secure)

    def _session_cookie(
        self, token: str, ttl_s: float, request: Optional[Request] = None
    ) -> str:
        secure = bool(self.config.api.tls_cert) or (
            request is not None and request.scheme == "https"
        )
        return session_cookie_header(
            token,
            max_age=int(ttl_s),
            secure=secure,
        )

    # -- dispatch ------------------------------------------------------

    def dispatch(self, request: Request) -> Response:
        try:
            return self._dispatch(request)
        except HTTPError:
            raise
        except Exception as err:
            log.error(
                "web request failed: %s",
                _safe_error(str(err)),
                extra={"event": "web.request_failed", "path": request.path},
            )
            log.debug("web traceback", exc_info=True)
            raise HTTPError(500, "internal server error")

    def _dispatch(self, request: Request) -> Response:
        path = request.path
        if path.startswith("/static/"):
            return self._static(request, path[len("/static/") :])
        if path == "/api/health":
            return _json_response({"ok": True, "version": __version__})

        auth_enabled = bool(self.config.auth.enabled)
        needs_setup = auth_enabled and self.auth_store.needs_setup()

        if path == "/setup":
            return self._handle_setup(request, needs_setup)
        if path == "/login":
            return self._handle_login(request, needs_setup)

        principal = self._principal(request)
        if principal is None:
            if path.startswith("/api/"):
                raise HTTPError(401, "authentication required")
            return _redirect("/setup" if needs_setup else "/login", status=302)
        request.principal = principal

        if path == "/api/health":
            return _json_response({"ok": True, "version": __version__})

        chosen = None
        match = None
        for method, pattern, permission, handler in self._routes:
            if method != request.method and not (
                request.method == "HEAD" and method == "GET"
            ):
                continue
            found = pattern.fullmatch(path)
            if found is not None:
                chosen = (method, permission, handler)
                match = found
                break
        if chosen is None:
            raise HTTPError(404, "not found")
        _method, permission, handler = chosen
        if not self._allowed(principal, permission):
            if path.startswith("/api/"):
                raise HTTPError(403, "insufficient permissions")
            raise HTTPError(403, "insufficient permissions")
        self._check_csrf(request, principal)
        response = handler(request, match, principal)
        return response

    def _static(self, request: Request, name: str) -> Response:
        if request.method not in ("GET", "HEAD"):
            raise HTTPError(405, "method not allowed")
        entry = _STATIC_FILES.get(name)
        if entry is None:
            raise HTTPError(404, "not found")
        content_type, filename = entry
        root = Path(__file__).resolve().parent / "static"
        path = resolve_under(root, filename)
        if path is None or not path.is_file():
            raise HTTPError(404, "not found")
        headers = {}
        try:
            mtime = path.stat().st_mtime
        except OSError as err:
            raise HTTPError(404, "not found") from err
        with self._static_cache_lock:
            cached = self._static_cache.get(filename)
            if cached is not None and cached[0] == mtime:
                payload = cached[1]
            else:
                payload = path.read_bytes()
                self._static_cache[filename] = (mtime, payload)
        if name == "sw.js":
            headers["Service-Worker-Allowed"] = "/"
            headers["Cache-Control"] = "no-cache"
        else:
            headers["Cache-Control"] = "public, max-age=3600"
        return Response(
            body=payload, content_type=content_type, headers=headers
        )

    # -- setup/login ---------------------------------------------------

    def _setup_allowed(self, request: Request) -> bool:
        token = str(self.config.api.setup_token or "")
        if token:
            supplied = (
                request.headers.get("x-setup-token")
                or request.form.get("setup_token")
                or _safe_query(request, "token")
                or ""
            )
            return constant_time_compare(str(supplied), token)
        if self.config.api.trust_proxy:
            # Behind a reverse proxy the TCP peer is the proxy, so loopback
            # cannot prove the client is local; require api.setup_token.
            return False
        if any(
            name in request.headers
            for name in ("x-forwarded-for", "x-forwarded-proto", "forwarded", "x-real-ip")
        ):
            return False
        if self.config.auth.allow_loopback_setup:
            return _is_loopback(request.peer_ip) and _is_loopback(request.client_ip)
        return False

    def _new_csrf(self, request: Request, response: Response) -> str:
        # Issue a fresh server-generated token rather than trusting a
        # client-supplied double-submit cookie.
        token = secrets.token_urlsafe(24)
        response.cookies.append(self._csrf_cookie(token, request))
        return token

    def _handle_setup(self, request: Request, needs_setup: bool) -> Response:
        if not self.config.auth.enabled or not needs_setup:
            return _redirect("/", status=302)
        if request.method == "GET":
            response = Response()
            csrf = self._new_csrf(request, response)
            token_field = (
                '<label>Setup token <input name="setup_token" type="password" autocomplete="off"></label>'
                if self.config.api.setup_token
                else ""
            )
            body = (
                '<p>Create the first administrator account. Face recognition is '
                "optional and requires explicit confirmation; new installs start "
                "with biometric processing disabled.</p>"
                '<form method="post" action="/setup" class="stack">'
                '<input type="hidden" name="_csrf" value="%s">%s'
                '<label>Username <input name="username" required minlength="3" maxlength="32" autocomplete="username"></label>'
                '<label>Password (at least 8 characters) <input name="password" type="password" required minlength="8" autocomplete="new-password"></label>'
                '<label>Confirm password <input name="password_confirm" type="password" required minlength="8" autocomplete="new-password"></label>'
                '<label><span><input type="checkbox" name="face_opt_in" value="1"> Enable biometric face recognition (I have read the notice and will follow local law)</span></label>'
                '<p class="muted">Vigil is local-only: no cloud, no telemetry. Privacy notice templates are in docs/compliance/.</p>'
                '<button type="submit">Create administrator</button></form>'
                % (escape(csrf), token_field)
            )
            response.body = render_page("First-run setup", body, login=True, notice="")
            response.content_type = "text/html; charset=utf-8"
            return response
        if request.method != "POST":
            raise HTTPError(405, "method not allowed")
        cookie = request.cookies.get("vigil_csrf") or ""
        supplied = request.form.get("_csrf") or request.headers.get("x-csrf-token") or ""
        if not cookie or not supplied or not hmac.compare_digest(cookie, supplied):
            raise HTTPError(403, "CSRF token is missing or invalid")
        if not self._setup_allowed(request):
            raise HTTPError(403, "setup is only allowed from loopback or with the setup token")
        username = str(request.form.get("username") or "").strip()
        password = str(request.form.get("password") or "")
        confirm = str(request.form.get("password_confirm") or "")
        if password != confirm:
            raise HTTPError(400, "passwords do not match")
        try:
            candidate = self.config.model_copy(deep=True)
            opt_in = _bool(request.form.get("face_opt_in"))
            if not opt_in:
                candidate.face.detector = "none"
            else:
                if candidate.face.detector == "none":
                    candidate.face.detector = "dlib_cnn"
            data_dir_value = str(request.form.get("data_dir") or "").strip()
            if data_dir_value:
                candidate.storage.data_dir = data_dir_value
            if self.config_path is not None:
                candidate.api.enabled = True
                try:
                    save_config(
                        self.config_path,
                        candidate,
                        secrets=self.context.secrets,
                    )
                except Exception as err:
                    raise HTTPError(500, _safe_error("could not save config: %s" % err))
            self.config.face.detector = candidate.face.detector
            self.config.storage.data_dir = candidate.storage.data_dir
            self.config.api.enabled = True
            apply_config = getattr(self.context, "apply_config", None)
            if callable(apply_config):
                try:
                    apply_config()
                except Exception:
                    log.exception("setup could not apply face opt-in change")
            user_id = self.auth_store.create_user(username, password, "admin")
        except ValueError as err:
            raise HTTPError(400, _safe_error(str(err)))
        session = self.auth_store.create_session(
            user_id,
            ttl_s=float(self.config.auth.session_ttl_hours) * 3600,
            ip=request.client_ip,
            user_agent=request.headers.get("user-agent"),
        )
        self.audit_store.record(
            "setup.complete",
            username=username,
            user_id=user_id,
            ip=request.client_ip,
            detail={"face_opt_in": opt_in},
        )
        response = _redirect("/", status=303)
        response.cookies.append(
            self._session_cookie(
                session["token"],
                self.config.auth.session_ttl_hours * 3600,
                request,
            )
        )
        response.cookies.append(self._csrf_cookie(session["csrf_token"], request))
        return response

    def _handle_login(self, request: Request, needs_setup: bool) -> Response:
        if not self.config.auth.enabled:
            return _redirect("/", status=302)
        if needs_setup:
            return _redirect("/setup", status=302)
        if request.method == "GET":
            if self._principal(request) is not None:
                return _redirect("/", status=302)
            response = Response()
            csrf = self._new_csrf(request, response)
            body = (
                '<form method="post" action="/login" class="stack">'
                '<input type="hidden" name="_csrf" value="%s">'
                '<label>Username <input name="username" required autocomplete="username"></label>'
                '<label>Password <input name="password" type="password" required autocomplete="current-password"></label>'
                '<button type="submit">Sign in</button></form>'
                % escape(csrf)
            )
            response.body = render_page("Sign in", body, login=True)
            return response
        if request.method != "POST":
            raise HTTPError(405, "method not allowed")
        cookie = request.cookies.get("vigil_csrf") or ""
        supplied = request.form.get("_csrf") or request.headers.get("x-csrf-token") or ""
        if not cookie or not supplied or not hmac.compare_digest(cookie, supplied):
            raise HTTPError(403, "CSRF token is missing or invalid")
        username = str(request.form.get("username") or "").strip()
        password = str(request.form.get("password") or "")
        key = "%s:%s" % (request.client_ip, username.lower())
        ip_key = "ip:%s" % request.client_ip
        allowed, retry = self._limiter.allowed(key)
        if allowed:
            allowed, retry = self._ip_limiter.allowed(ip_key)
        if not allowed:
            self.audit_store.record(
                "login.locked",
                username=username,
                ip=request.client_ip,
            )
            raise HTTPError(
                429,
                "too many login attempts; try again later",
                headers={"Retry-After": str(retry)},
            )
        user = self.auth_store.verify(username, password)
        if user is None:
            self._limiter.failure(key)
            self._ip_limiter.failure(ip_key)
            self.audit_store.record(
                "login.failed", username=username, ip=request.client_ip
            )
            response = Response(
                status=401,
                body=render_page(
                    "Sign in",
                    '<p class="error">Invalid username or password.</p>'
                    '<p><a href="/login">Try again</a></p>',
                    login=True,
                ),
            )
            return response
        self._limiter.success(key)
        self._ip_limiter.success(ip_key)
        session = self.auth_store.create_session(
            user["id"],
            ttl_s=float(self.config.auth.session_ttl_hours) * 3600,
            ip=request.client_ip,
            user_agent=request.headers.get("user-agent"),
        )
        self.audit_store.record(
            "login.success",
            username=user["username"],
            user_id=user["id"],
            ip=request.client_ip,
        )
        response = _redirect("/", status=303)
        response.cookies.append(
            self._session_cookie(
                session["token"],
                self.config.auth.session_ttl_hours * 3600,
                request,
            )
        )
        response.cookies.append(self._csrf_cookie(session["csrf_token"], request))
        return response

    def _logout(self, request: Request, match, principal: Dict[str, Any]) -> Response:
        token = request.cookies.get("vigil_session")
        if token:
            self.auth_store.delete_session(token)
        self._audit(request, "logout")
        response = _redirect("/login", status=303)
        response.cookies.append(
            clear_session_cookie_header(
                secure=bool(self.config.api.tls_cert) or request.scheme == "https"
            )
        )
        return response

    # -- page handlers -------------------------------------------------

    def _page_home(self, request, match, principal) -> Response:
        return _redirect("/live", status=302)

    def _page_live(self, request, match, principal) -> Response:
        ids = list(getattr(self.context.manager, "camera_ids", []) or [])
        if not ids:
            body = '<p class="muted">No enabled cameras. Add one on the Cameras page.</p>'
        else:
            tiles = []
            for camera_id in ids:
                restream = getattr(self.context, "restream", None)
                restream_info = (
                    restream.camera_endpoint(camera_id) if restream is not None else {}
                )
                if restream_info.get("available") and restream_info.get("stream_page_local"):
                    stream_link = (
                        ' · <a href="%s" target="_blank" rel="noopener">WebRTC/MSE (local sidecar)</a>'
                        % escape(restream_info["stream_page_local"])
                    )
                else:
                    stream_link = ""
                tiles.append(
                    '<section class="tile"><h2>%s</h2>'
                    '<img alt="Live view of %s" src="/api/cameras/%s/live.mjpg">'
                    '<p class="muted">MJPEG live%s</p></section>'
                    % (
                        escape(camera_id),
                        escape(camera_id),
                        escape(camera_id),
                        stream_link,
                    )
                )
            body = '<div class="grid">%s</div>' % "".join(tiles)
        return Response(
            body=render_page(
                "Live", body, user=principal["user"], csrf=principal.get("csrf", ""), active="live"
            )
        )

    def _page_playback(self, request, match, principal) -> Response:
        cameras = list(getattr(self.context.manager, "camera_ids", []) or [])
        options = "".join(
            '<option value="%s">%s</option>' % (escape(item), escape(item))
            for item in cameras
        )
        body = (
            '<form data-playback class="row">'
            '<label>Camera <select name="camera">%s</select></label>'
            '<label>Start <input name="start" type="datetime-local"></label>'
            '<label>End <input name="end" type="datetime-local"></label>'
            '<button type="submit">Load</button></form>'
            '<p><video data-playback-video controls playsinline></video></p>'
            '<div class="row"><label>Scrub '
            '<input data-playback-scrub type="range" min="0" max="1000" value="0"></label>'
            '<span data-playback-time class="muted"></span></div>'
            '<div class="row"><label>Timeline zoom '
            '<input data-playback-zoom type="range" min="1" max="8" value="1"></label>'
            '<span data-playback-range class="muted"></span></div>'
            '<div class="timeline-wrap"><div data-playback-timeline class="timeline-track"></div></div>'
            '<div data-playback-list class="timeline muted">No recordings loaded.</div>'
            '<h2>Export clip</h2>'
            '<form data-playback-export class="row">'
            '<label>Start <input name="start" type="datetime-local"></label>'
            '<label>End <input name="end" type="datetime-local"></label>'
            '<label><span><input type="checkbox" name="redact"> Redact faces / full frame</span></label>'
            '<button type="submit">Export MP4</button>'
            '<span data-export-status class="muted"></span></form>'
            % options
        )
        return Response(
            body=render_page(
                "Playback",
                body,
                user=principal["user"],
                csrf=principal.get("csrf", ""),
                active="playback",
            )
        )

    def _page_events(self, request, match, principal) -> Response:
        events = self._filtered_events(request)
        rows = []
        for row in events:
            person = self._person_label(row)
            snapshot = (
                '<a href="/api/snapshots/%s">snapshot</a>' % escape(row["snapshot_id"])
                if row.get("snapshot_id")
                else ""
            )
            clip = (
                '<a href="/api/events/%s/clip">clip</a>' % escape(row["id"])
                if row.get("id")
                else ""
            )
            rows.append(
                [
                    escape(time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(row["ts_start"]))),
                    escape(row.get("camera_id")),
                    escape(row.get("type")),
                    escape(person),
                    escape("" if row.get("score") is None else "%.3f" % float(row["score"])),
                    snapshot,
                    clip,
                ]
            )
        query = request.query
        camera = escape(query.get("camera", [""])[0])
        filters = (
            '<form method="get" action="/events" class="row">'
            '<label>Camera <input name="camera" value="%s"></label>'
            '<label>Type <input name="type" value="%s"></label>'
            '<label><span><input type="checkbox" name="alerts" value="1"%s> Alerts only</span></label>'
            '<button type="submit">Filter</button>'
            '<a href="/api/events/export.csv">Export CSV</a></form>'
            % (camera, escape(query.get("type", [""])[0]), " checked" if query.get("alerts") else "")
        )
        body = filters + table(
            ["Time", "Camera", "Type", "Person", "Score", "Snapshot", "Clip"], rows
        )
        if not rows:
            body += '<p class="muted">No events match.</p>'
        return Response(
            body=render_page(
                "Events",
                body,
                user=principal["user"],
                csrf=principal.get("csrf", ""),
                active="events",
            )
        )

    def _page_people(self, request, match, principal) -> Response:
        rows = self.context.reader.people()
        people_rows = []
        for row in rows:
            pid = int(row["id"])
            actions = (
                '<form data-api-form="/api/people/%d/photos" data-method="POST" class="row">'
                '<input type="file" name="photo" accept="image/*" required>'
                '<button type="submit">Add photo</button></form>'
                '<button type="button" data-api-action="/api/people/%d" data-method="DELETE" '
                'data-confirm="Delete this person, photos and embeddings?">Delete</button>'
                % (pid, pid)
            )
            people_rows.append(
                [
                    escape(row.get("name")),
                    escape(row.get("role")),
                    escape("yes" if row.get("enabled", 1) else "no"),
                    escape("yes" if row.get("watchlist") else "no"),
                    escape(row.get("threshold_override") if row.get("threshold_override") is not None else ""),
                    actions,
                ]
            )
        clusters = self.cluster_store.list(50)
        cluster_html = ""
        if clusters:
            cluster_rows = []
            for item in clusters:
                cid = int(item["id"])
                cluster_rows.append(
                    [
                        escape(cid),
                        escape(time.strftime("%Y-%m-%d %H:%M", time.localtime(item["last_seen"]))),
                        escape(item.get("n_visits")),
                        (
                            '<form data-api-form="/api/clusters/%d/promote" data-method="POST" class="row">'
                            '<input name="name" placeholder="New person name" required>'
                            '<button type="submit">Promote</button></form>'
                            '<form data-api-form="/api/clusters/%d/merge" data-method="POST" class="row">'
                            '<input name="target_id" type="number" min="1" placeholder="Merge into ID" required>'
                            '<button type="submit">Merge</button></form>'
                            '<button type="button" data-api-action="/api/clusters/%d/delete" data-method="POST" '
                            'data-body=\'{"delete_events":true,"delete_snapshots":true}\' '
                            'data-confirm="Delete this cluster and its events/snapshots?">Delete</button>'
                            % (cid, cid, cid)
                        ),
                    ]
                )
            cluster_html = "<h2>Unknown visitors</h2>" + table(
                ["Cluster", "Last seen", "Visits", "Review"], cluster_rows
            )
        body = (
            '<p><a href="/api/calibration/report" target="_blank">Calibration report</a></p>'
            '<form data-api-form="/api/people" data-method="POST" class="row">'
            '<label>Name <input name="name" required></label>'
            '<label>Role <input name="role" value="resident"></label>'
            '<button type="submit">Add person</button></form>'
            + table(["Name", "Role", "Enabled", "Watchlist", "Threshold", "Actions"], people_rows)
            + cluster_html
        )
        return Response(
            body=render_page(
                "People",
                body,
                user=principal["user"],
                csrf=principal.get("csrf", ""),
                active="people",
            )
        )

    def _page_cameras(self, request, match, principal) -> Response:
        rows = []
        for camera in self.config.cameras:
            source = "vault" if camera.source == "vault" else redact_text(camera.source)
            rows.append(
                [
                    escape(camera.id),
                    escape(camera.name),
                    escape(source),
                    escape("yes" if camera.enabled else "no"),
                ]
            )
        ptz_sections = []
        for camera in self.config.cameras:
            if not str(camera.source).lower().startswith("onvif://"):
                continue
            ptz_sections.append(
                '<div class="panel" data-ptz-camera="%s">'
                '<h3>%s</h3>'
                '<label>Profile token <input data-ptz-profile required></label>'
                '<div class="row">'
                '<button type="button" data-ptz-move data-pan="-0.4" title="Pan left" aria-label="Pan left">◀</button>'
                '<button type="button" data-ptz-move data-tilt="0.4" title="Tilt up" aria-label="Tilt up">▲</button>'
                '<button type="button" data-ptz-move data-tilt="-0.4" title="Tilt down" aria-label="Tilt down">▼</button>'
                '<button type="button" data-ptz-move data-pan="0.4" title="Pan right" aria-label="Pan right">▶</button>'
                '<button type="button" data-ptz-move data-zoom="0.4" title="Zoom in" aria-label="Zoom in">+</button>'
                '<button type="button" data-ptz-move data-zoom="-0.4" title="Zoom out" aria-label="Zoom out">−</button>'
                '<button type="button" data-ptz-stop>Stop</button>'
                '<span class="muted" data-ptz-status></span>'
                '</div></div>'
                % (escape(camera.id), escape(camera.name))
            )
        ptz_html = (
            "<h2>ONVIF PTZ</h2>" + "".join(ptz_sections)
            if ptz_sections
            else ""
        )
        body = (
            '<form data-api-form="/api/cameras" data-method="POST" class="stack">'
            '<label>ID <input name="id" required pattern="[a-z0-9][a-z0-9_-]*"></label>'
            '<label>Name <input name="name" required></label>'
            '<label>Source URL or file <input name="source" required></label>'
            '<button type="submit">Add camera</button></form>'
            "<h2>Configured cameras</h2>"
            + table(["ID", "Name", "Source", "Enabled"], rows)
            + "<h2>ONVIF discovery</h2>"
            '<div class="row"><button type="button" data-onvif-discover>Discover ONVIF devices</button>'
            '<span data-onvif-status class="muted"></span></div>'
            '<pre data-onvif-results hidden></pre>'
            '<form data-onvif-profiles class="row">'
            '<label>Host <input name="host" required></label>'
            '<label>Username <input name="username" autocomplete="off"></label>'
            '<label>Password <input name="password" type="password" autocomplete="off"></label>'
            '<button type="submit">Get profiles</button></form>'
            + ptz_html
        )
        return Response(
            body=render_page(
                "Cameras",
                body,
                user=principal["user"],
                csrf=principal.get("csrf", ""),
                active="cameras",
            )
        )

    def _page_settings(self, request, match, principal) -> Response:
        safe = self._safe_config_toml()
        body = (
            '<p class="muted">Edit TOML directly, or use <code>vigil config set</code>. '
            "Unknown keys are rejected. Secrets are stored in the vault.</p>"
            '<form data-settings-form class="stack">'
            "<textarea spellcheck=\"false\">%s</textarea>"
            '<div class="row"><button type="submit">Save and apply</button>'
            '<span data-settings-feedback class="muted"></span></div></form>'
            % escape(safe)
        )
        return Response(
            body=render_page(
                "Settings",
                body,
                user=principal["user"],
                csrf=principal.get("csrf", ""),
                active="settings",
            )
        )

    def _page_notifications(self, request, match, principal) -> Response:
        channels = self.config.notifications.channels
        channel_rows = [
            [
                escape(item.id or item.type),
                escape(item.type),
                escape("yes" if item.enabled else "no"),
                escape(", ".join(item.events) or "all"),
                escape(item.cooldown_s),
            ]
            for item in channels
        ]
        deliveries = self.context.reader.notifications(limit=100)
        delivery_rows = [
            [
                escape(time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(row["created_at"]))),
                escape(row.get("channel")),
                escape(row.get("status")),
                escape(row.get("reason") or row.get("error") or ""),
                escape(row.get("attempts", 0)),
            ]
            for row in deliveries
        ]
        body = (
            "<h2>Channels</h2>"
            + table(["Channel", "Type", "Enabled", "Events", "Cooldown"], channel_rows)
            + "<h2>Delivery log</h2>"
            + table(["Time", "Channel", "Status", "Reason", "Attempts"], delivery_rows)
        )
        return Response(
            body=render_page(
                "Notifications",
                body,
                user=principal["user"],
                csrf=principal.get("csrf", ""),
                active="notifications",
            )
        )

    def _page_diagnostics(self, request, match, principal) -> Response:
        report = self._diagnostics_report()
        body = "<pre>%s</pre>" % escape(json.dumps(report, indent=2, default=str))
        return Response(
            body=render_page(
                "Diagnostics",
                body,
                user=principal["user"],
                csrf=principal.get("csrf", ""),
                active="diagnostics",
            )
        )

    def _page_users(self, request, match, principal) -> Response:
        users = self.auth_store.list_users()
        user_rows = [
            [
                escape(item["id"]),
                escape(item["username"]),
                escape(item["role"]),
                escape("yes" if item["enabled"] else "no"),
            ]
            for item in users
        ]
        keys = self.auth_store.list_api_keys()
        key_rows = [
            [
                escape(item["id"]),
                escape(item["name"]),
                escape(item["prefix"]),
                escape(item["role"]),
                escape("revoked" if item.get("revoked_at") else "active"),
            ]
            for item in keys
        ]
        body = (
            '<form data-api-form="/api/auth/users" data-method="POST" class="row">'
            '<label>Username <input name="username" required></label>'
            '<label>Password <input name="password" type="password" required minlength="8"></label>'
            '<label>Role <select name="role"><option value="viewer">viewer</option>'
            '<option value="operator">operator</option><option value="admin">admin</option></select></label>'
            '<button type="submit">Add user</button></form>'
            + table(["ID", "Username", "Role", "Enabled"], user_rows)
            + '<h2>API keys</h2>'
            '<form data-api-form="/api/auth/api-keys" data-method="POST" class="row">'
            '<label>Name <input name="name" required></label>'
            '<label>Role <select name="role"><option value="viewer">viewer</option>'
            '<option value="operator">operator</option><option value="admin">admin</option></select></label>'
            '<button type="submit">Create key</button></form>'
            + table(["ID", "Name", "Prefix", "Role", "Status"], key_rows)
        )
        return Response(
            body=render_page(
                "Users",
                body,
                user=principal["user"],
                csrf=principal.get("csrf", ""),
                active="users",
            )
        )

    def _page_audit(self, request, match, principal) -> Response:
        rows = self.audit_store.list(limit=300)
        audit_rows = [
            [
                escape(time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(row["ts"]))),
                escape(row.get("username") or ""),
                escape(row.get("action")),
                escape(row.get("target") or ""),
                escape(row.get("ip") or ""),
            ]
            for row in rows
        ]
        body = (
            '<p><a href="/api/audit/export.csv">Export CSV</a></p>'
            + table(["Time", "User", "Action", "Target", "IP"], audit_rows)
        )
        return Response(
            body=render_page(
                "Audit",
                body,
                user=principal["user"],
                csrf=principal.get("csrf", ""),
                active="audit",
            )
        )

    def _page_backup(self, request, match, principal) -> Response:
        backups = self._list_backups()
        rows = [
            [
                escape(name),
                escape("%.1f KB" % (size / 1024.0)),
                '<a href="/api/backups/%s">Download</a>' % escape(name),
                '<button type="button" data-api-action="/api/backups/%s/restore" '
                'data-method="POST" data-confirm="Restore this backup on next restart?">'
                "Restore on restart</button>" % escape(name),
            ]
            for name, size in backups
        ]
        body = (
            '<form data-api-form="/api/backups" data-method="POST" class="row">'
            '<button type="submit">Create SQLite backup</button></form>'
            '<p class="muted">Restore is staged safely and applied before the next '
            "launch; the current database is backed up first.</p>"
            + table(["Backup", "Size", "Download", "Restore"], rows)
        )
        return Response(
            body=render_page(
                "Backup",
                body,
                user=principal["user"],
                csrf=principal.get("csrf", ""),
                active="backup",
            )
        )

    def _page_licenses(self, request, match, principal) -> Response:
        body = "<pre>%s</pre>" % escape(third_party_licenses_text())
        return Response(
            body=render_page(
                "Licenses",
                body,
                user=principal["user"],
                csrf=principal.get("csrf", ""),
                active="licenses",
            )
        )

    # -- data helpers --------------------------------------------------

    def _person_label(self, row: Dict[str, Any]) -> str:
        if row.get("person_id") is not None:
            return self.context.names.get(int(row["person_id"]), "#%s" % row["person_id"])
        if row.get("type") == EventType.STRANGER and row.get("unknown_cluster_id"):
            return "Unknown #%s" % row["unknown_cluster_id"]
        if row.get("type") == EventType.UNCERTAIN_FACE:
            return "Uncertain"
        return ""

    def _filtered_events(self, request: Request) -> List[Dict[str, Any]]:
        limit = int(request.query_one("limit", "200") or 200)
        limit = max(1, min(1000, limit))
        since = _parse_time(request.query_one("since"))
        alerts = _bool(request.query_one("alerts", "0"))
        alert_ids = [
            pid for pid, meta in (self.context.people_meta or {}).items()
            if meta.get("role_alert") or meta.get("watchlist")
        ]
        return self.context.reader.events(
            limit=limit,
            camera_id=request.query_one("camera") or None,
            event_type=request.query_one("type") or None,
            since=since,
            alerts_only=alerts,
            alert_person_ids=alert_ids,
        )

    def _safe_config_toml(self) -> str:
        from ..secrets import protected_config
        import tomlkit

        safe = protected_config(
            self.config.model_copy(deep=True), None, persist=False
        )
        data = _mask_config_dict(safe.model_dump(mode="json", exclude_none=True))
        return tomlkit.dumps(data)

    def _save_config_model(self, candidate: VigilConfig, request: Request) -> None:
        target = self.config_path or getattr(self.context, "config_path", None) or default_config_path()
        target = Path(target)
        previous_bytes = target.read_bytes() if target.exists() else None
        live_config = getattr(self.context, "config", self.config)
        try:
            previous_model = live_config.model_copy(deep=True)
        except Exception:
            previous_model = None
        try:
            save_config(target, candidate, secrets=self.context.secrets)
            reload_fn = getattr(self.context, "reload_config", None)
            if callable(reload_fn):
                reload_fn(target)
            else:
                for name in candidate.model_fields:
                    if name in ("schema", "include"):
                        continue
                    setattr(self.config, name, getattr(candidate, name))
            self.config_path = target
            try:
                self.context.config_path = target
            except Exception:
                pass
        except Exception as err:
            # Roll back the file and live config to the previous state.
            try:
                if previous_bytes is None:
                    if target.exists():
                        target.unlink()
                else:
                    target.write_bytes(previous_bytes)
                reload_fn = getattr(self.context, "reload_config", None)
                if callable(reload_fn) and target.exists():
                    reload_fn(target)
                elif previous_model is not None:
                    for field_name in previous_model.model_fields:
                        if field_name in ("schema", "include"):
                            continue
                        setattr(live_config, field_name, getattr(previous_model, field_name))
            except Exception:
                log.exception("config rollback failed", extra={"event": "web.config_rollback_failed"})
            raise HTTPError(400, _safe_error("could not apply config: %s" % err))

    def _diagnostics_report(self) -> Dict[str, Any]:
        report = build_report(self.context)
        recordings = getattr(self.context, "recordings", None)
        storage = getattr(self.context, "storage_manager", None)
        report["recording"] = recordings.status() if recordings is not None else {}
        report["storage"] = storage.stats() if storage is not None else {}
        restream = getattr(self.context, "restream", None)
        report["restream"] = (
            restream.status(include_paths=True) if restream is not None else {}
        )
        report["web"] = {
            "listen": self.config.api.listen,
            "auth_enabled": bool(self.config.auth.enabled),
            "tls": bool(self.config.api.tls_cert),
        }
        report["config"]["schema"] = int(self.config.schema)
        report["config"]["api_enabled"] = bool(self.config.api.enabled)
        report["config"]["record_enabled"] = bool(self.config.record.enabled)
        report["config"]["object_detection"] = bool(self.config.detection.enabled)
        return report

    # -- API handlers --------------------------------------------------

    def _api_me(self, request, match, principal) -> Response:
        return _json_response(
            {
                "username": principal["username"],
                "role": principal["role"],
                "auth": principal["kind"],
            }
        )

    def _api_events(self, request, match, principal) -> Response:
        rows = self._filtered_events(request)
        for row in rows:
            row["person_name"] = self._person_label(row)
            if row.get("snapshot_id"):
                row["snapshot_url"] = "/api/snapshots/%s" % row["snapshot_id"]
        return _json_response(rows)

    def _api_events_delete(self, request, match, principal) -> Response:
        data = request.json_dict()
        camera = data.get("camera")
        person_id = data.get("person_id")
        raw_before = data.get("before")
        before = None
        if raw_before is not None:
            if isinstance(raw_before, bool):
                raise HTTPError(400, "invalid before value")
            if isinstance(raw_before, (int, float)):
                before = float(raw_before)
            else:
                before = _parse_time(str(raw_before))
                if before is None:
                    raise HTTPError(400, "invalid before value")
        if not camera and person_id is None and before is None:
            raise HTTPError(400, "at least one filter (camera, person_id, before) is required")
        from sqlalchemy import and_, delete

        from ..storage.schema import event as event_table

        clauses = []
        if camera:
            clauses.append(event_table.c.camera_id == str(camera))
        if person_id is not None:
            clauses.append(event_table.c.person_id == int(person_id))
        if before is not None:
            clauses.append(event_table.c.ts_start < float(before))
        with self.context.database.engine.begin() as conn:
            result = conn.execute(delete(event_table).where(and_(*clauses)))
            deleted = int(result.rowcount or 0)
        self._audit(request, "events.delete", detail={"filters": data, "deleted": deleted})
        return _json_response({"deleted": deleted})

    def _api_events_export(self, request, match, principal) -> Response:
        rows = self._filtered_events(request)
        output = io.StringIO()
        columns = ["id", "time", "camera", "type", "person", "score", "zone", "unknown_cluster"]
        writer = csv.DictWriter(output, fieldnames=columns)
        writer.writeheader()
        for row in rows:
            writer.writerow(
                {
                    "id": row.get("id"),
                    "time": csv_cell(time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(row["ts_start"]))),
                    "camera": csv_cell(row.get("camera_id") or ""),
                    "type": csv_cell(row.get("type") or ""),
                    "person": csv_cell(self._person_label(row)),
                    "score": "" if row.get("score") is None else "%.3f" % float(row["score"]),
                    "zone": csv_cell(row.get("zone") or ""),
                    "unknown_cluster": csv_cell(row.get("unknown_cluster_id") or ""),
                }
            )
        self._audit(request, "events.export", detail={"rows": len(rows)})
        return Response(
            body=output.getvalue(),
            content_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": attachment_header("events.csv")},
        )

    def _api_event_clip(self, request, match, principal) -> Response:
        from sqlalchemy import select

        from ..storage.schema import event as event_table

        event_id = int(match.group(1))
        with self.context.database.engine.connect() as conn:
            row = conn.execute(
                select(event_table).where(event_table.c.id == event_id)
            ).first()
        if row is None:
            raise HTTPError(404, "event not found")
        camera_id = str(row.camera_id)
        try:
            camera = self.config.camera(camera_id)
            record_cfg = self.config.record_for(camera)
            pre = float(record_cfg.pre_capture_s)
            post = float(record_cfg.post_capture_s)
        except Exception:
            pre, post = 5.0, 10.0
        start = max(0.0, float(row.ts_start) - pre)
        end = float(row.ts_end if row.ts_end is not None else row.ts_start) + post
        redact_value = request.query_one("redact")
        redact = (
            _bool(redact_value)
            if redact_value is not None
            else bool(self.config.privacy.blur_export_default)
        )
        out_dir = exports_dir(self.config, self.context.data_path)
        private_dir(out_dir)
        target = out_dir / ("event-%d-%s.mp4" % (event_id, secrets.token_hex(4)))
        try:
            result = self.context.clips.export_clip(
                camera_id, start, end, target, redact=redact
            )
        except Exception as err:
            try:
                if target.exists():
                    target.unlink()
            except OSError:
                pass
            raise HTTPError(400, _safe_error(str(err)))
        self._audit(
            request,
            "clips.event_export",
            target=str(event_id),
            detail={"camera": camera_id, "pre": pre, "post": post, "redact": redact},
        )
        return Response(
            file=target,
            file_size=target.stat().st_size,
            content_type="video/mp4",
            attachment="vigil-event-%d.mp4" % event_id,
            delete_after=True,
        )

    def _api_calibration_report(self, request, match, principal) -> Response:
        from ..calibration_report import build_calibration_report

        return _json_response(build_calibration_report(self.context))

    def _api_events_stream(self, request, match, principal) -> Response:
        bus = getattr(self.context, "bus", None)

        def stream(handler, head):
            if head:
                return
            queue = bus.subscribe(256) if bus is not None else None
            try:
                deadline = time.monotonic() + 30.0
                handler.wfile.write(b": connected\n\n")
                handler.wfile.flush()
                while time.monotonic() < deadline and not self.stop_event.is_set():
                    if queue is not None:
                        record = queue.get(timeout=1.0)
                        if isinstance(record, EventRecord):
                            payload = json.dumps(
                                {
                                    "camera_id": record.camera_id,
                                    "type": record.type,
                                    "ts_start": record.ts_start,
                                    "zone": record.zone,
                                    "person_id": record.person_id,
                                }
                            )
                            handler.wfile.write(("data: %s\n\n" % payload).encode("utf-8"))
                            handler.wfile.flush()
                            continue
                    if queue is None:
                        time.sleep(1.0)
            except (BrokenPipeError, ConnectionResetError, OSError):
                pass
            finally:
                if queue is not None and bus is not None:
                    bus.unsubscribe(queue)

        return Response(
            content_type="text/event-stream; charset=utf-8",
            headers={"Cache-Control": "no-store", "Connection": "close"},
            stream=stream,
        )

    def _api_people(self, request, match, principal) -> Response:
        rows = self.context.reader.people()
        return _json_response(rows)

    def _api_people_create(self, request, match, principal) -> Response:
        data = request.json_dict()
        name = str(data.get("name") or "").strip()
        if not name:
            raise HTTPError(400, "name is required")
        try:
            person_id = self.context.people_store.add(
                name,
                data.get("notes"),
                bool(data.get("enabled", True)),
                alias=data.get("alias"),
                role=data.get("role", "resident"),
                notify_enabled=bool(data.get("notify_enabled", True)),
                watchlist=bool(data.get("watchlist", False)),
                threshold_override=data.get("threshold_override"),
            )
        except Exception as err:
            raise HTTPError(400, _safe_error(str(err)))
        self.context.refresh_people_state()
        self._audit(request, "people.create", target=str(person_id), detail={"name": name})
        return _json_response({"id": person_id, "name": name}, status=201)

    def _api_person(self, request, match, principal) -> Response:
        row = self.context.reader.person(int(match.group(1)))
        if row is None:
            raise HTTPError(404, "person not found")
        return _json_response(row)

    def _api_person_update(self, request, match, principal) -> Response:
        pid = int(match.group(1))
        existing = self.context.reader.person(pid)
        if existing is None:
            raise HTTPError(404, "person not found")
        data = request.json_dict()
        try:
            self.context.people_store.update(
                pid,
                name=str(data.get("name", existing.get("name") or "")),
                notes=data.get("notes", existing.get("notes")),
                enabled=bool(data.get("enabled", existing.get("enabled", 1))),
                alias=data.get("alias", existing.get("alias")),
                role=data.get("role", existing.get("role") or "resident"),
                notify_enabled=bool(data.get("notify_enabled", existing.get("notify_enabled", 1))),
                watchlist=bool(data.get("watchlist", existing.get("watchlist", 0))),
                threshold_override=data.get("threshold_override", existing.get("threshold_override")),
            )
        except Exception as err:
            raise HTTPError(400, _safe_error(str(err)))
        self.context.rebuild_gallery()
        self.context.refresh_people_state()
        self._audit(request, "people.update", target=str(pid))
        return _json_response(self.context.reader.person(pid))

    def _api_person_delete(self, request, match, principal) -> Response:
        pid = int(match.group(1))
        if self.context.reader.person(pid) is None:
            raise HTTPError(404, "person not found")
        delete_events = _bool(request.query_one("delete_events", "0"))
        delete_snapshots = _bool(request.query_one("delete_snapshots", "0"))
        snapshot_paths: List[str] = []
        if delete_events:
            from sqlalchemy import delete, select

            from ..storage.schema import event as event_table, snapshot as snapshot_table
            engine = self.context.database.engine
            with engine.begin() as conn:
                snapshot_ids = [
                    int(row[0])
                    for row in conn.execute(
                        select(event_table.c.snapshot_id).where(
                            event_table.c.person_id == pid,
                            event_table.c.snapshot_id.is_not(None),
                        )
                    ).all()
                ]
                conn.execute(delete(event_table).where(event_table.c.person_id == pid))
                conn.execute(
                    event_table.update()
                    .where(event_table.c.person_id == pid)
                    .values(person_id=None)
                )
                if delete_snapshots and snapshot_ids:
                    snapshot_paths = [
                        str(row[0])
                        for row in conn.execute(
                            select(snapshot_table.c.path).where(
                                snapshot_table.c.id.in_(snapshot_ids)
                            )
                        ).all()
                    ]
                    conn.execute(
                        delete(snapshot_table).where(
                            snapshot_table.c.id.in_(snapshot_ids)
                        )
                    )
        self.context.delete_person(pid)
        self.context.rebuild_gallery()
        snap_root = snapshots_dir(self.config, self.context.data_path)
        for raw in snapshot_paths:
            path = resolve_under(snap_root, raw)
            if path is not None and path.is_file():
                try:
                    path.unlink()
                except OSError:
                    pass
        self._audit(
            request,
            "people.delete",
            target=str(pid),
            detail={"delete_events": delete_events, "delete_snapshots": delete_snapshots},
        )
        return _json_response({"deleted": True, "id": pid})

    def _api_person_photo(self, request, match, principal) -> Response:
        pid = int(match.group(1))
        if self.context.reader.person(pid) is None:
            raise HTTPError(404, "person not found")
        uploads = list(request.files.get("photo", [])) + list(request.files.get("photos", []))
        if not uploads:
            raise HTTPError(400, "a photo file is required")
        temp_dir = Path(self.context.data_path) / "tmp"
        private_dir(temp_dir)
        results = []
        for upload in uploads:
            suffix = Path(str(upload.get("filename") or "photo.jpg")).suffix.lower()
            if suffix not in (".jpg", ".jpeg", ".png", ".bmp", ".webp"):
                suffix = ".jpg"
            temp = temp_dir / ("upload-%s%s" % (secrets.token_hex(8), suffix))
            try:
                temp.write_bytes(upload["data"])
                ok, message = self.context.add_person_photo(pid, temp)
            finally:
                try:
                    temp.unlink()
                except OSError:
                    pass
            results.append({"ok": bool(ok), "message": message})
        self.context.refresh_people_state()
        self._audit(request, "people.photo", target=str(pid), detail={"count": len(results)})
        return _json_response({"results": results})

    def _api_clusters(self, request, match, principal) -> Response:
        return _json_response(self.cluster_store.list(200))

    def _api_cluster_merge(self, request, match, principal) -> Response:
        source_id = int(match.group(1))
        data = request.json_dict()
        try:
            target_id = int(data.get("target_id"))
            merged = self.cluster_store.merge(source_id, target_id)
        except Exception as err:
            raise HTTPError(400, _safe_error(str(err)))
        self._audit(request, "clusters.merge", target=str(source_id), detail={"into": target_id})
        return _json_response(merged)

    def _api_cluster_promote(self, request, match, principal) -> Response:
        cluster_id = int(match.group(1))
        cluster = self.cluster_store.get(cluster_id)
        if cluster is None:
            raise HTTPError(404, "cluster not found")
        data = request.json_dict()
        name = str(data.get("name") or "").strip()
        if not name:
            raise HTTPError(400, "name is required")
        try:
            person_id = self.context.people_store.add(
                name,
                data.get("notes"),
                True,
                alias=data.get("alias"),
                role=data.get("role", "resident"),
                notify_enabled=bool(data.get("notify_enabled", True)),
                watchlist=bool(data.get("watchlist", False)),
                threshold_override=data.get("threshold_override"),
            )
        except Exception as err:
            raise HTTPError(400, _safe_error(str(err)))
        # Attach a snapshot photo if one exists for this cluster.
        from sqlalchemy import select

        from ..storage.schema import event as event_table
        snap_id = None
        with self.context.database.engine.connect() as conn:
            row = conn.execute(
                select(event_table.c.snapshot_id)
                .where(
                    event_table.c.unknown_cluster_id == cluster_id,
                    event_table.c.snapshot_id.is_not(None),
                )
                .limit(1)
            ).first()
            if row is not None:
                snap_id = int(row[0])
        if snap_id is not None:
            snap = self.context.reader.snapshot(snap_id)
            if snap and snap.get("path"):
                path = resolve_under(
                    snapshots_dir(self.config, self.context.data_path),
                    str(snap["path"]),
                )
                if path is not None and path.is_file():
                    try:
                        self.context.add_person_photo(person_id, path)
                    except Exception:
                        log.exception("cluster promote photo import failed")
        from sqlalchemy import delete, update

        from ..storage.schema import unknown_cluster as cluster_table
        with self.context.database.engine.begin() as conn:
            conn.execute(
                update(event_table)
                .where(event_table.c.unknown_cluster_id == cluster_id)
                .values(
                    unknown_cluster_id=None,
                    person_id=person_id,
                    type=EventType.KNOWN_FACE,
                )
            )
            conn.execute(delete(cluster_table).where(cluster_table.c.id == cluster_id))
        self.context.rebuild_gallery()
        self.context.refresh_people_state()
        self._audit(
            request,
            "clusters.promote",
            target=str(cluster_id),
            detail={"person_id": person_id, "name": name},
        )
        return _json_response({"id": person_id, "name": name}, status=201)

    def _api_cluster_delete(self, request, match, principal) -> Response:
        cluster_id = int(match.group(1))
        data = request.json_dict()
        result = self.cluster_store.delete(
            cluster_id,
            delete_events=bool(data.get("delete_events", True)),
            delete_snapshots=bool(data.get("delete_snapshots", False)),
        )
        snap_root = snapshots_dir(self.config, self.context.data_path)
        for raw in result.get("snapshot_paths", []):
            path = resolve_under(snap_root, raw)
            if path is not None and path.is_file():
                try:
                    path.unlink()
                except OSError:
                    pass
        self._audit(request, "clusters.delete", target=str(cluster_id), detail=result)
        return _json_response(result)

    def _camera_summary(self, camera: CameraConfig) -> Dict[str, Any]:
        state = getattr(self.context.manager, "state", lambda _id: None)(camera.id)
        return {
            "id": camera.id,
            "name": camera.name,
            "source": "vault" if camera.source == "vault" else redact_text(camera.source),
            "enabled": camera.enabled,
            "analysis_stream": camera.analysis_stream,
            "record_stream": camera.record_stream,
            "state": getattr(state, "value", state) if state is not None else None,
        }

    def _api_cameras(self, request, match, principal) -> Response:
        return _json_response([self._camera_summary(camera) for camera in self.config.cameras])

    def _api_camera_save(self, request, match, principal) -> Response:
        data = request.json_dict()
        existing_id = match.group(1) if match and match.groups() else None
        candidate = self.config.model_copy(deep=True)
        if existing_id:
            try:
                old = candidate.camera(existing_id)
            except KeyError as err:
                raise HTTPError(404, "camera not found") from err
            payload = old.model_dump(mode="python")
            payload.update({key: value for key, value in data.items() if value is not None})
            try:
                updated = CameraConfig.model_validate(payload)
            except Exception as err:
                raise HTTPError(400, _safe_error(str(err)))
            for index, camera in enumerate(candidate.cameras):
                if camera.id == existing_id:
                    candidate.cameras[index] = updated
                    break
            camera_id = existing_id
        else:
            try:
                created = CameraConfig.model_validate(
                    {
                        "id": data.get("id"),
                        "name": data.get("name"),
                        "source": data.get("source"),
                        "enabled": bool(data.get("enabled", True)),
                    }
                )
            except Exception as err:
                raise HTTPError(400, _safe_error(str(err)))
            if any(camera.id == created.id for camera in candidate.cameras):
                raise HTTPError(409, "camera id already exists")
            candidate.cameras.append(created)
            camera_id = created.id
        # Persist through the vault-aware save; restore the previous vault
        # value if validation/save fails so a rejected edit cannot rotate the
        # stored credential.
        try:
            old_secret = self.context.secrets.get(camera_id)
        except Exception:
            old_secret = None
        try:
            self._save_config_model(candidate, request)
        except Exception:
            try:
                if old_secret is not None:
                    self.context.secrets.set(camera_id, old_secret)
                else:
                    self.context.secrets.delete(camera_id)
            except Exception:
                pass
            raise
        self._audit(request, "cameras.save", target=str(camera_id))
        try:
            saved = self._camera_summary(self.config.camera(camera_id))
        except Exception:
            saved = {"id": camera_id}
        return _json_response(saved, status=201 if not existing_id else 200)

    def _api_camera_delete(self, request, match, principal) -> Response:
        camera_id = str(match.group(1))
        candidate = self.config.model_copy(deep=True)
        remaining = [camera for camera in candidate.cameras if camera.id != camera_id]
        if len(remaining) == len(candidate.cameras):
            raise HTTPError(404, "camera not found")
        candidate.cameras = remaining
        self._save_config_model(candidate, request)
        try:
            self.context.forget_camera_secret(camera_id)
        except Exception:
            pass
        self._audit(request, "cameras.delete", target=camera_id)
        return _json_response({"deleted": True, "id": camera_id})

    def _api_camera_test(self, request, match, principal) -> Response:
        camera_id = str(match.group(1))
        try:
            camera = self.config.camera(camera_id)
        except KeyError as err:
            raise HTTPError(404, "camera not found") from err
        data = request.json_dict()
        source = str(data.get("source") or self.config.stream_url(camera, "analysis"))
        if source.lower().startswith("onvif://"):
            return _json_response({"ok": False, "error": "resolve ONVIF profiles before testing RTSP"})
        capture = cv2.VideoCapture(source)
        try:
            ok = bool(capture.isOpened())
        finally:
            try:
                capture.release()
            except Exception:
                pass
        if not ok:
            raise HTTPError(400, "could not open camera source")
        self._audit(request, "cameras.test", target=camera_id)
        return _json_response({"ok": True})

    def _api_onvif_discover(self, request, match, principal) -> Response:
        try:
            from ..onvif import discover
        except Exception as err:
            raise HTTPError(503, _safe_error("ONVIF support is unavailable: %s" % err))
        try:
            devices = discover(timeout=2.0)
        except Exception as err:
            raise HTTPError(502, _safe_error(str(err)))
        self._audit(request, "onvif.discover", detail={"devices": len(devices)})
        return _json_response(
            [
                {
                    "xaddrs": item.xaddrs,
                    "types": item.types,
                    "scopes": item.scopes,
                }
                for item in devices
            ]
        )

    def _api_onvif_profiles(self, request, match, principal) -> Response:
        data = request.json_dict()
        try:
            from ..onvif import OnvifClient
        except Exception as err:
            raise HTTPError(503, _safe_error("ONVIF support is unavailable: %s" % err))
        client = OnvifClient(
            str(data.get("host") or ""),
            str(data.get("username") or ""),
            str(data.get("password") or ""),
            timeout=float(data.get("timeout") or 5.0),
        )
        try:
            info = client.device_information()
            profiles = client.profiles()
            result = {
                "device": info,
                "profiles": [
                    {
                        "token": item.token,
                        "name": item.name,
                        "width": getattr(item, "width", 0),
                        "height": getattr(item, "height", 0),
                    }
                    for item in profiles
                ],
            }
            self._audit(request, "onvif.profiles", target=str(data.get("host") or ""), detail={"profiles": len(profiles)})
            return _json_response(result)
        except Exception as err:
            raise HTTPError(502, _safe_error(str(err)))

    def _api_camera_ptz(self, request, match, principal) -> Response:
        camera_id = str(match.group(1))
        try:
            camera = self.config.camera(camera_id)
        except KeyError as err:
            raise HTTPError(404, "camera not found") from err
        data = request.json_dict()
        try:
            from ..onvif import OnvifClient
        except Exception as err:
            raise HTTPError(503, _safe_error("ONVIF support is unavailable: %s" % err))
        source = camera.source if camera.source.lower().startswith("onvif://") else ""
        if not source:
            raise HTTPError(400, "camera source is not ONVIF")
        from urllib.parse import unquote

        parsed = urlsplit(source)
        host = str(data.get("host") or parsed.hostname or "")
        username = str(data.get("username") or unquote(parsed.username or ""))
        password = str(data.get("password") or unquote(parsed.password or ""))
        if not host:
            raise HTTPError(400, "camera source has no ONVIF host")
        client = OnvifClient(
            host,
            username,
            password,
            port=parsed.port,
        )
        profile = str(data.get("profile_token") or "")
        action = str(data.get("action") or "stop")
        try:
            if action == "move":
                client.continuous_move(
                    profile,
                    float(data.get("pan", 0.0)),
                    float(data.get("tilt", 0.0)),
                    float(data.get("zoom", 0.0)),
                )
            elif action == "absolute":
                client.absolute_move(
                    profile,
                    float(data.get("pan", 0.0)),
                    float(data.get("tilt", 0.0)),
                    float(data.get("zoom", 0.0)),
                )
            elif action == "stop":
                client.stop_ptz(profile)
            else:
                raise HTTPError(400, "action must be move, absolute or stop")
        except HTTPError:
            raise
        except Exception as err:
            raise HTTPError(502, _safe_error(str(err)))
        self._audit(request, "ptz.%s" % action, target=camera_id)
        return _json_response({"ok": True})

    def _api_recordings(self, request, match, principal) -> Response:
        camera = request.query_one("camera") or None
        start = _parse_time(request.query_one("start"))
        end = _parse_time(request.query_one("end"))
        limit_value = request.query_one("limit")
        if limit_value:
            try:
                limit = max(1, min(2000, int(limit_value)))
            except (TypeError, ValueError) as err:
                raise HTTPError(400, "limit must be an integer") from err
        else:
            limit = 500
        rows = self.recording_store.segments(
            camera, start, end, limit=limit, newest_first=True
        )
        return _json_response(rows)

    def _api_recording(self, request, match, principal) -> Response:
        row = self.recording_store.get(int(match.group(1)))
        if row is None:
            raise HTTPError(404, "recording not found")
        return _json_response(row)

    def _recording_path(self, row: Dict[str, Any]) -> Path:
        path = resolve_under(recordings_dir(self.config, self.context.data_path), str(row.get("path") or ""))
        if path is None or not path.is_file():
            raise HTTPError(404, "recording file is missing")
        return path

    def _api_recording_stream(self, request, match, principal) -> Response:
        row = self.recording_store.get(int(match.group(1)))
        if row is None:
            raise HTTPError(404, "recording not found")
        path = self._recording_path(row)
        size = path.stat().st_size
        try:
            parsed = parse_range(request.headers.get("range"), size)
        except RangeError as err:
            raise HTTPError(416, str(err), headers={"Content-Range": "bytes */%d" % size})
        if parsed is None:
            return Response(
                file=path,
                file_size=size,
                content_type="video/mp4",
                headers={"Accept-Ranges": "bytes"},
            )
        start, end = parsed
        return Response(
            status=206,
            file=path,
            file_range=(start, end),
            file_size=size,
            content_type="video/mp4",
            headers={
                "Accept-Ranges": "bytes",
                "Content-Range": "bytes %d-%d/%d" % (start, end, size),
            },
        )

    def _api_recording_delete(self, request, match, principal) -> Response:
        segment_id = int(match.group(1))
        row = self.recording_store.get(segment_id)
        if row is None:
            raise HTTPError(404, "recording not found")
        path = resolve_under(recordings_dir(self.config, self.context.data_path), str(row.get("path") or ""))
        if path is not None and path.is_file():
            try:
                path.unlink()
            except OSError as err:
                raise HTTPError(500, _safe_error("could not delete segment: %s" % err))
        self.recording_store.delete(segment_id)
        self._audit(request, "recordings.delete", target=str(segment_id))
        return _json_response({"deleted": True, "id": segment_id})

    def _api_clip_export(self, request, match, principal) -> Response:
        data = request.json_dict()
        camera = str(data.get("camera") or "")
        start = _parse_time(str(data.get("start")) if data.get("start") is not None else None)
        end = _parse_time(str(data.get("end")) if data.get("end") is not None else None)
        if not camera or start is None or end is None:
            raise HTTPError(400, "camera, start and end are required")
        redact_value = data.get("redact", self.config.privacy.blur_export_default)
        redact = redact_value if isinstance(redact_value, bool) else _bool(redact_value)
        out_dir = exports_dir(self.config, self.context.data_path)
        private_dir(out_dir)
        target = out_dir / ("clip-%s.mp4" % secrets.token_hex(8))
        try:
            result = self.context.clips.export_clip(
                camera, start, end, target, redact=redact
            )
        except Exception as err:
            try:
                if target.exists():
                    target.unlink()
            except OSError:
                pass
            raise HTTPError(400, _safe_error(str(err)))
        self._audit(
            request,
            "clips.export",
            target=camera,
            detail={"start": start, "end": end, "redact": redact, "segments": result.get("segments")},
        )
        return Response(
            file=target,
            file_size=target.stat().st_size,
            content_type="video/mp4",
            attachment="vigil-%s.mp4" % camera,
            delete_after=True,
        )

    def _api_snapshot(self, request, match, principal) -> Response:
        row = self.context.reader.snapshot(int(match.group(1)))
        if row is None:
            raise HTTPError(404, "snapshot not found")
        path = resolve_under(
            snapshots_dir(self.config, self.context.data_path), str(row.get("path") or "")
        )
        if path is None or not path.is_file():
            raise HTTPError(404, "snapshot file is missing")
        return Response(
            file=path,
            file_size=path.stat().st_size,
            content_type="image/jpeg",
        )

    def _latest_frame(self, camera_id: str) -> Optional[Frame]:
        try:
            queue = self.context.manager.display_queue(camera_id)
            return queue.latest()
        except KeyError:
            return None

    def _jpeg_for_frame(self, camera_id: str, frame: Frame, quality: int = 80) -> Optional[bytes]:
        image = getattr(frame, "image", None)
        if image is None:
            return None
        with self._jpeg_cache_lock:
            cached = self._jpeg_cache.get(camera_id)
            if cached is not None and cached[0] is frame:
                return cached[1]
            cached_image = None if cached is None else getattr(cached[0], "image", None)
            if cached is not None and cached_image is image:
                return cached[1]
        work = image
        try:
            height, width = work.shape[:2]
            if width > 640:
                scale = 640.0 / float(width)
                work = cv2.resize(
                    work,
                    (640, max(1, int(round(height * scale)))),
                    interpolation=cv2.INTER_AREA,
                )
        except Exception:
            work = image
        ok, encoded = cv2.imencode(
            ".jpg", work, [int(cv2.IMWRITE_JPEG_QUALITY), int(quality)]
        )
        if not ok:
            return None
        payload = encoded.tobytes()
        with self._jpeg_cache_lock:
            if len(self._jpeg_cache) > 64 and camera_id not in self._jpeg_cache:
                self._jpeg_cache.pop(next(iter(self._jpeg_cache)), None)
            self._jpeg_cache[camera_id] = (frame, payload)
        return payload

    def _api_snapshot_live(self, request, match, principal) -> Response:
        camera_id = str(match.group(1))
        if camera_id not in list(getattr(self.context.manager, "camera_ids", []) or []):
            raise HTTPError(404, "camera not found or disabled")
        frame = self._latest_frame(camera_id)
        if frame is None or getattr(frame, "image", None) is None:
            raise HTTPError(503, "no frame is available yet")
        payload = self._jpeg_for_frame(camera_id, frame, quality=85)
        if payload is None:
            raise HTTPError(500, "could not encode snapshot")
        return Response(body=payload, content_type="image/jpeg")

    def _api_live_mjpeg(self, request, match, principal) -> Response:
        camera_id = str(match.group(1))
        if camera_id not in list(getattr(self.context.manager, "camera_ids", []) or []):
            raise HTTPError(404, "camera not found or disabled")
        fps = max(1.0, min(15.0, float(self.config.display.grid_fps)))

        def stream(handler, head):
            if head:
                return
            boundary = b"vigilframe"
            interval = 1.0 / fps
            last_frame = None
            try:
                while not self.stop_event.is_set():
                    frame = self._latest_frame(camera_id)
                    if (
                        frame is not None
                        and frame is not last_frame
                        and getattr(frame, "image", None) is not None
                    ):
                        last_frame = frame
                        payload = self._jpeg_for_frame(camera_id, frame, quality=78)
                        if payload:
                            handler.wfile.write(
                                b"--" + boundary + b"\r\nContent-Type: image/jpeg\r\n"
                                b"Content-Length: " + str(len(payload)).encode() + b"\r\n\r\n"
                            )
                            handler.wfile.write(payload)
                            handler.wfile.write(b"\r\n")
                            handler.wfile.flush()
                    self.stop_event.wait(interval)
            except (BrokenPipeError, ConnectionResetError, OSError):
                pass

        return Response(
            content_type="multipart/x-mixed-replace; boundary=vigilframe",
            headers={"Cache-Control": "no-store", "Connection": "close"},
            stream=stream,
        )

    def _api_restream(self, request, match, principal) -> Response:
        manager = getattr(self.context, "restream", None)
        if manager is None:
            return _json_response({"enabled": False, "available": False, "mode": "mjpeg"})
        return _json_response(manager.status())

    def _api_camera_restream(self, request, match, principal) -> Response:
        camera_id = str(match.group(1))
        if camera_id not in list(getattr(self.context.manager, "camera_ids", []) or []):
            raise HTTPError(404, "camera not found or disabled")
        manager = getattr(self.context, "restream", None)
        if manager is None:
            return _json_response(
                {
                    "camera_id": camera_id,
                    "mode": "mjpeg",
                    "fallback": "mjpeg",
                    "available": False,
                    "mjpeg_url": "/api/cameras/%s/live.mjpg" % camera_id,
                }
            )
        return _json_response(manager.camera_endpoint(camera_id))

    def _api_notifications(self, request, match, principal) -> Response:
        return _json_response(self.context.reader.notifications(limit=200))

    def _api_diagnostics(self, request, match, principal) -> Response:
        return _json_response(self._diagnostics_report())

    def _api_metrics(self, request, match, principal) -> Response:
        stats = {}
        try:
            stats = self.context.stats() or {}
        except Exception:
            stats = {}
        inference = stats.get("inference") or {}
        database = stats.get("database") or {}
        lines = [
            "# HELP vigil_events_total Number of events stored",
            "# TYPE vigil_events_total gauge",
            "vigil_events_total %s" % (self.context.reader.count_events() or 0),
            "vigil_people_total %s" % (self.context.reader.count_people() or 0),
            "vigil_snapshots_total %s" % (self.context.reader.count_snapshots() or 0),
            "vigil_unknown_clusters_total %s" % (self.context.reader.count_unknown_clusters() or 0),
            "vigil_recording_segments %s" % self.recording_store.count(),
            "vigil_recording_bytes %s" % self.recording_store.total_bytes(),
            "vigil_inference_frames %s" % inference.get("frames", 0),
            "vigil_inference_dropped %s" % inference.get("dropped", 0),
            "vigil_db_inserted %s" % database.get("inserted", 0),
            "vigil_db_duplicates %s" % database.get("duplicates", 0),
            "vigil_web_info{version=\"%s\"} 1" % __version__,
        ]
        return Response(body="\n".join(lines) + "\n", content_type="text/plain; version=0.0.4; charset=utf-8")

    def _api_sizing(self, request, match, principal) -> Response:
        from ..sizing import estimate

        try:
            cameras = int(request.query_one("cameras", "4") or 4)
            bitrate = float(request.query_one("bitrate_mbps", "2") or 2)
            days = float(request.query_one("days", "30") or 30)
            audio = float(request.query_one("audio_bitrate_mbps", "0") or 0)
            overhead = float(request.query_one("overhead_pct", "0") or 0)
        except ValueError as err:
            raise HTTPError(400, "sizing inputs must be numbers") from err
        if cameras < 0 or bitrate < 0 or days < 0 or audio < 0 or overhead < 0:
            raise HTTPError(400, "sizing inputs must not be negative")
        return _json_response(
            estimate(
                cameras,
                bitrate,
                days,
                audio_bitrate_mbps=audio,
                overhead_pct=overhead,
            )
        )

    def _api_config_get(self, request, match, principal) -> Response:
        data = _mask_config_dict(
            self.config.model_dump(mode="json", exclude_none=True)
        )
        for camera in data.get("cameras", []):
            source = camera.get("source")
            if not source or source == "vault":
                continue
            if has_credentials(str(source)):
                camera["source"] = "vault"
            else:
                camera["source"] = redact_text(str(source))
        data["toml"] = self._safe_config_toml()
        data["config_path"] = str(self.config_path or "")
        return _json_response(data)

    @staticmethod
    def _check_resolved_channel_secrets(candidate: VigilConfig) -> None:
        missing = unresolved_channel_secrets(candidate)
        if missing:
            raise HTTPError(
                400,
                "no stored notification secret for: %s" % ", ".join(missing),
            )

    def _parse_config_text(self, text: str) -> VigilConfig:
        if not isinstance(text, str) or not text.strip():
            raise HTTPError(400, "config TOML is required")
        import tempfile

        target = Path(self.config_path or getattr(self.context, "config_path", None) or default_config_path())
        target.parent.mkdir(parents=True, exist_ok=True)
        handle, temp_name = tempfile.mkstemp(prefix=".vigil-validate-", suffix=".toml", dir=str(target.parent))
        temp_path = Path(temp_name)
        try:
            with open(handle, "w", encoding="utf-8") as stream:
                stream.write(text)
            candidate = load_config(temp_path, env={})
        except ConfigError as err:
            raise HTTPError(400, _safe_error(str(err)))
        finally:
            try:
                temp_path.unlink()
            except OSError:
                pass
        _restore_config_secrets(candidate, self.config)
        check = candidate.model_copy(deep=True)
        try:
            resolve_camera_sources(check, self.context.secrets)
        except SecretError as err:
            raise HTTPError(400, _safe_error(str(err)))
        missing = [camera.id for camera in check.cameras if camera.source == "vault"]
        if missing:
            raise HTTPError(400, "no stored secret for camera(s): %s" % ", ".join(missing))
        self._check_resolved_channel_secrets(check)
        return candidate

    def _api_config_validate(self, request, match, principal) -> Response:
        data = request.json_dict()
        text = data.get("toml")
        if text is None and request.body:
            text = request.body.decode("utf-8", "replace")
        candidate = self._parse_config_text(str(text or ""))
        return _json_response(
            {
                "ok": True,
                "schema": candidate.schema,
                "cameras": len(candidate.cameras),
                "api_enabled": candidate.api.enabled,
                "recording_enabled": candidate.record.enabled,
            }
        )

    def _api_config_save(self, request, match, principal) -> Response:
        data = request.json_dict()
        text = data.get("toml")
        if text is None:
            if isinstance(request.json_body, dict) and any(
                key in request.json_body for key in ("face", "api", "cameras", "record", "auth")
            ):
                text = json.dumps(request.json_body)
            else:
                text = request.body.decode("utf-8", "replace")
        if isinstance(text, str) and text.lstrip().startswith("{"):
            # JSON config input is convenient for automation/tests.
            try:
                raw = json.loads(text)
                if isinstance(raw, dict):
                    raw = {
                        key: value
                        for key, value in raw.items()
                        if key not in ("toml", "config_path")
                    }
                candidate = VigilConfig.model_validate(raw)
            except Exception as err:
                raise HTTPError(400, _safe_error(str(err)))
            _restore_config_secrets(candidate, self.config)
            check = candidate.model_copy(deep=True)
            resolve_camera_sources(check, self.context.secrets)
            missing = [camera.id for camera in check.cameras if camera.source == "vault"]
            if missing:
                raise HTTPError(400, "no stored secret for camera(s): %s" % ", ".join(missing))
            self._check_resolved_channel_secrets(check)
        else:
            candidate = self._parse_config_text(str(text or ""))
        previous = self.config.model_copy(deep=True)
        if not self._full_api_scope(principal):
            if (
                candidate.auth.model_dump() != previous.auth.model_dump()
                or candidate.api.model_dump() != previous.api.model_dump()
            ):
                raise HTTPError(
                    403,
                    "a scoped API key cannot change authentication or API exposure settings",
                )
        self._save_config_model(candidate, request)
        if self.config.api.enabled != previous.api.enabled or self.config.api.listen != previous.api.listen:
            schedule = getattr(self.context, "_schedule_web_reconfigure", None)
            if callable(schedule):
                try:
                    schedule()
                except Exception:
                    log.exception("web reconfigure after config save failed")
        self._audit(request, "config.change", detail={"schema": self.config.schema})
        return _json_response({"ok": True, "applied": True})

    def _api_users(self, request, match, principal) -> Response:
        return _json_response(self.auth_store.list_users())

    @staticmethod
    def _full_api_scope(principal: Dict[str, Any]) -> bool:
        if principal.get("kind") != "api":
            return True
        scopes = principal.get("scopes") or []
        return not scopes or "*" in scopes

    def _api_user_create(self, request, match, principal) -> Response:
        data = request.json_dict()
        if (
            str(data.get("role") or "viewer") == "admin"
            and not self._full_api_scope(principal)
        ):
            raise HTTPError(403, "a scoped API key cannot create an administrator")
        try:
            user_id = self.auth_store.create_user(
                str(data.get("username") or ""),
                str(data.get("password") or ""),
                str(data.get("role") or "viewer"),
            )
        except ValueError as err:
            raise HTTPError(400, _safe_error(str(err)))
        self._audit(request, "users.create", target=str(user_id), detail={"username": data.get("username"), "role": data.get("role")})
        return _json_response({"id": user_id, "username": data.get("username"), "role": data.get("role")}, status=201)

    def _api_user_update(self, request, match, principal) -> Response:
        user_id = int(match.group(1))
        data = request.json_dict()
        existing = self.auth_store.get_user(user_id)
        if existing is None:
            raise HTTPError(404, "user not found")
        if (
            not self._full_api_scope(principal)
            and (
                existing["role"] == "admin"
                or str(data.get("role") or existing["role"]) == "admin"
            )
        ):
            raise HTTPError(403, "a scoped API key cannot modify administrator accounts")
        becomes_non_admin = "role" in data and str(data["role"]) != "admin"
        becomes_disabled = "enabled" in data and not bool(data["enabled"])
        if (
            existing["role"] == "admin"
            and existing["enabled"]
            and (becomes_non_admin or becomes_disabled)
            and self.auth_store.enabled_admin_count() <= 1
        ):
            raise HTTPError(400, "cannot remove the last enabled administrator")
        try:
            if "role" in data:
                self.auth_store.set_role(user_id, str(data["role"]))
            if "enabled" in data:
                self.auth_store.set_enabled(user_id, bool(data["enabled"]))
            if data.get("password"):
                self.auth_store.set_password(user_id, str(data["password"]))
        except ValueError as err:
            raise HTTPError(400, _safe_error(str(err)))
        self._audit(request, "users.update", target=str(user_id))
        return _json_response(self.auth_store.get_user(user_id))

    def _api_user_delete(self, request, match, principal) -> Response:
        user_id = int(match.group(1))
        if user_id == int((principal.get("user") or {}).get("id") or 0):
            raise HTTPError(400, "cannot delete your own account")
        existing = self.auth_store.get_user(user_id)
        if (
            existing is not None
            and existing["role"] == "admin"
            and not self._full_api_scope(principal)
        ):
            raise HTTPError(403, "a scoped API key cannot delete an administrator")
        if (
            existing is not None
            and existing["role"] == "admin"
            and existing["enabled"]
            and self.auth_store.enabled_admin_count() <= 1
        ):
            raise HTTPError(400, "cannot remove the last enabled administrator")
        try:
            self.auth_store.delete_user(user_id)
        except ValueError as err:
            raise HTTPError(400, _safe_error(str(err)))
        self._audit(request, "users.delete", target=str(user_id))
        return _json_response({"deleted": True, "id": user_id})

    def _api_keys(self, request, match, principal) -> Response:
        return _json_response(self.auth_store.list_api_keys())

    def _api_key_create(self, request, match, principal) -> Response:
        data = request.json_dict()
        if not self._full_api_scope(principal):
            raise HTTPError(403, "a scoped API key cannot create API keys")
        try:
            key = self.auth_store.create_api_key(
                str(data.get("name") or ""),
                str(data.get("role") or "viewer"),
                scopes=data.get("scopes"),
            )
        except ValueError as err:
            raise HTTPError(400, _safe_error(str(err)))
        self._audit(request, "api_keys.create", target=str(key["id"]), detail={"name": key["name"], "role": key["role"]})
        return _json_response(key, status=201)

    def _api_key_revoke(self, request, match, principal) -> Response:
        key_id = int(match.group(1))
        self.auth_store.revoke_api_key(key_id)
        self._audit(request, "api_keys.revoke", target=str(key_id))
        return _json_response({"revoked": True, "id": key_id})

    def _api_audit(self, request, match, principal) -> Response:
        limit = max(1, min(1000, int(request.query_one("limit", "200") or 200)))
        return _json_response(self.audit_store.list(limit=limit, action=request.query_one("action")))

    def _api_audit_export(self, request, match, principal) -> Response:
        rows = self.audit_store.list(limit=1000)
        output = io.StringIO()
        writer = csv.writer(output)
        writer.writerow(["id", "time", "username", "action", "target", "ip", "detail"])
        for row in rows:
            writer.writerow(
                [
                    row.get("id"),
                    time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(row["ts"])),
                    csv_cell(row.get("username") or ""),
                    csv_cell(row.get("action") or ""),
                    csv_cell(row.get("target") or ""),
                    csv_cell(row.get("ip") or ""),
                    csv_cell(json.dumps(row.get("detail"), default=str) if row.get("detail") else ""),
                ]
            )
        self._audit(request, "audit.export")
        return Response(
            body=output.getvalue(),
            content_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": attachment_header("audit.csv")},
        )

    def _backup_root(self) -> Path:
        root = backups_dir(self.config, self.context.data_path)
        private_dir(root)
        return root

    def _list_backups(self) -> List[Tuple[str, int]]:
        root = self._backup_root()
        result = []
        for path in sorted(root.glob("vigil-*.db")):
            if path.is_file():
                result.append((path.name, path.stat().st_size))
        return result

    def _api_backups(self, request, match, principal) -> Response:
        return _json_response([{"name": name, "size": size} for name, size in self._list_backups()])

    def _api_backup_create(self, request, match, principal) -> Response:
        from ..backup import create_backup

        try:
            result = create_backup(self.config, self.context.data_path)
        except FileNotFoundError as err:
            raise HTTPError(404, _safe_error(str(err))) from err
        except (ValueError, OSError, sqlite3.Error) as err:
            raise HTTPError(400, _safe_error(str(err))) from err
        self._audit(request, "backup.create", target=result["name"])
        return _json_response(result, status=201)

    def _api_backup_restore(self, request, match, principal) -> Response:
        from ..backup import stage_restore

        name = str(match.group(1))
        try:
            result = stage_restore(self.config, self.context.data_path, name)
        except FileNotFoundError as err:
            raise HTTPError(404, "backup not found") from err
        except (ValueError, OSError, sqlite3.Error) as err:
            raise HTTPError(400, _safe_error(str(err))) from err
        self._audit(request, "backup.restore", target=name, detail={"restart_required": True})
        return _json_response(result)

    def _api_backup_download(self, request, match, principal) -> Response:
        name = str(match.group(1))
        if not re.match(r"^vigil-[A-Za-z0-9_.-]+\.db$", name):
            raise HTTPError(400, "invalid backup name")
        path = resolve_under(self._backup_root(), name)
        if path is None or not path.is_file():
            raise HTTPError(404, "backup not found")
        self._audit(request, "backup.download", target=name)
        return Response(
            file=path,
            file_size=path.stat().st_size,
            content_type="application/octet-stream",
            attachment=name,
        )


def constant_time_compare(left: str, right: str) -> bool:
    return hmac.compare_digest(str(left).encode("utf-8"), str(right).encode("utf-8"))


def _safe_query(request: Request, name: str) -> str:
    return request.query_one(name, "") or ""


class _VigilHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 64
    max_workers = 256

    def __init__(self, address, handler_class, app: WebApp):
        self._slots = threading.BoundedSemaphore(self.max_workers)
        super().__init__(address, handler_class)
        self.app = app

    def process_request(self, request, client_address):
        if not self._slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except Exception:
            self._slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._slots.release()


class _Handler(BaseHTTPRequestHandler):
    server_version = "Vigil"
    sys_version = ""
    protocol_version = "HTTP/1.1"
    timeout = 30

    def log_message(self, fmt, *args):
        log.debug("http %s", fmt % args)

    def _security_headers(self, response: Response) -> None:
        headers = {
            "Content-Security-Policy": (
                "default-src 'self'; img-src 'self' data:; style-src 'self'; "
                "script-src 'self'; worker-src 'self'; manifest-src 'self'; "
                "connect-src 'self'; frame-ancestors 'none'; "
                "base-uri 'none'; form-action 'self'"
            ),
            "X-Content-Type-Options": "nosniff",
            "X-Frame-Options": "DENY",
            "Referrer-Policy": "no-referrer",
            "Permissions-Policy": "geolocation=(), microphone=(), camera=()",
            "Cache-Control": "no-store",
        }
        if self.server.app.config.api.tls_cert:
            headers["Strict-Transport-Security"] = "max-age=31536000"
        headers.update(response.headers or {})
        for key, value in headers.items():
            self.send_header(key, value)
        for cookie in response.cookies or []:
            self.send_header("Set-Cookie", cookie)

    def _send(self, response: Response, request_method: str) -> None:
        head = request_method == "HEAD"
        if response.stream is not None:
            self.send_response(response.status)
            self.send_header("Content-Type", response.content_type)
            self._security_headers(response)
            self.send_header("Connection", "close")
            self.end_headers()
            if not head:
                response.stream(self, head)
            self.close_connection = True
            return
        if response.file is not None:
            path = Path(response.file)
            size = int(response.file_size or path.stat().st_size)
            start, end = 0, size - 1
            if response.file_range is not None:
                start, end = response.file_range
            length = max(0, end - start + 1)
            self.send_response(response.status)
            self.send_header("Content-Type", response.content_type)
            self.send_header("Content-Length", str(length))
            self.send_header("Accept-Ranges", "bytes")
            if response.attachment:
                self.send_header("Content-Disposition", attachment_header(response.attachment))
            if response.file_range is not None:
                self.send_header(
                    "Content-Range", "bytes %d-%d/%d" % (start, end, size)
                )
            self._security_headers(response)
            self.end_headers()
            if not head:
                try:
                    for chunk in iter_file_range(path, start, end):
                        self.wfile.write(chunk)
                except (BrokenPipeError, ConnectionResetError, OSError):
                    pass
            if response.delete_after:
                try:
                    path.unlink()
                except OSError:
                    pass
            return
        body = response.body
        if isinstance(body, str):
            payload = body.encode("utf-8")
        elif body is None:
            payload = b""
        else:
            payload = bytes(body)
        self.send_response(response.status)
        if response.content_type:
            self.send_header("Content-Type", response.content_type)
        self.send_header("Content-Length", str(len(payload)))
        if response.attachment:
            self.send_header("Content-Disposition", attachment_header(response.attachment))
        self._security_headers(response)
        self.end_headers()
        if not head:
            try:
                self.wfile.write(payload)
            except (BrokenPipeError, ConnectionResetError, OSError):
                pass

    def _handle(self) -> None:
        app: WebApp = self.server.app
        method = self.command.upper()
        try:
            request = app.build_request(self)
        except HTTPError as err:
            self._send_error_response(err, method)
            return
        except Exception as err:
            log.exception("request parse failed")
            self._send_error_response(HTTPError(400, _safe_error(str(err))), method)
            return
        try:
            response = app.dispatch(request)
        except HTTPError as err:
            self.close_connection = True
            self._send_error_response(err, method, request.path.startswith("/api/") or request.path.endswith(".csv"))
            return
        except Exception as err:
            log.error(
                "unhandled web request error: %s",
                _safe_error(str(err)),
                extra={"event": "web.unhandled", "path": request.path},
            )
            log.debug("traceback", exc_info=True)
            self.close_connection = True
            self._send_error_response(HTTPError(500, "internal server error"), method, request.path.startswith("/api/"))
            return
        self._send(response, method)

    def _send_error_response(self, err: HTTPError, method: str, as_json: Optional[bool] = None) -> None:
        self.close_connection = True
        wants_json = bool(as_json) or self.path.startswith("/api/")
        if wants_json:
            response = _json_response({"error": _safe_error(err.message)}, status=err.status)
        else:
            body = (
                '<p class="error">%s</p><p><a href="/">Home</a></p>'
                % escape(_safe_error(err.message))
            )
            response = Response(
                status=err.status,
                body=render_page("Error", body, login=True),
            )
        response.headers.update(err.headers)
        try:
            self._send(response, method)
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass

    def do_GET(self):
        self._handle()

    def do_HEAD(self):
        self._handle()

    def do_POST(self):
        self._handle()

    def do_PUT(self):
        self._handle()

    def do_PATCH(self):
        self._handle()

    def do_DELETE(self):
        self._handle()

    def do_OPTIONS(self):
        self._send_error_response(HTTPError(405, "method not allowed"), self.command, True)


class WebServer(threading.Thread):
    def __init__(
        self,
        context,
        config: VigilConfig,
        config_path: Optional[Path] = None,
        *,
        host: Optional[str] = None,
        port: Optional[int] = None,
    ) -> None:
        super().__init__(name="vigil-web", daemon=True)
        self.context = context
        self.config = config
        self.config_path = Path(config_path) if config_path is not None else getattr(context, "config_path", None)
        listen = str(config.api.listen or "127.0.0.1:8080")
        match = re.match(r"^(\[[0-9A-Fa-f:]+\]|[^:\s]+):(\d{1,5})$", listen)
        parsed_host = (match.group(1).strip("[]") if match else "127.0.0.1")
        parsed_port = int(match.group(2)) if match else 8080
        self.host = host if host is not None else parsed_host
        self.port = int(port if port is not None else parsed_port)
        self.app = WebApp(context, config, config_path=self.config_path)
        self._httpd: Optional[_VigilHTTPServer] = None
        self._started = threading.Event()
        self.error: Optional[str] = None

    @property
    def url(self) -> str:
        scheme = "https" if self.config.api.tls_cert else "http"
        host = self.host
        if host in ("0.0.0.0", "::", ""):
            host = "127.0.0.1"
        if ":" in host and not host.startswith("["):
            host = "[%s]" % host
        return "%s://%s:%d" % (scheme, host, self.port)

    def start(self) -> "WebServer":
        try:
            httpd = _VigilHTTPServer((self.host, self.port), _Handler, self.app)
            if self.config.api.tls_cert:
                context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
                context.minimum_version = ssl.TLSVersion.TLSv1_2
                context.load_cert_chain(self.config.api.tls_cert, self.config.api.tls_key)
                httpd.socket = context.wrap_socket(httpd.socket, server_side=True)
            self._httpd = httpd
            self.port = int(httpd.server_address[1])
        except Exception as err:
            self.error = _safe_error(str(err))
            log.error("web server could not bind: %s", self.error, extra={"event": "web.bind_failed"})
            raise
        super().start()
        self._started.wait(2.0)
        return self

    def serve_forever(self) -> None:
        httpd = self._httpd
        self._started.set()
        if httpd is None:
            return
        try:
            httpd.serve_forever(poll_interval=0.1)
        finally:
            try:
                httpd.server_close()
            except Exception:
                pass

    def run(self) -> None:
        self.serve_forever()

    def stop(self, timeout: float = 5.0) -> None:
        try:
            self.app.stop_event.set()
        except Exception:
            pass
        httpd = self._httpd
        if httpd is not None:
            try:
                httpd.shutdown()
            except Exception:
                pass
            try:
                httpd.server_close()
            except Exception:
                pass
        if self.is_alive() and threading.current_thread() is not self:
            self.join(timeout)
