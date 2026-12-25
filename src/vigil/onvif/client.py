"""ONVIF SOAP client with HTTP Digest auth and onvif:// source resolution.

Standard library only; no firmware-changing operations are implemented.
Passwords are never logged or included in exception messages.
"""

from __future__ import annotations

import re
import ssl
import sys
import urllib.error
import urllib.request
from typing import Callable, Dict, List, Optional
from urllib.parse import quote, unquote, urlsplit

from .errors import OnvifError
from .models import OnvifProfile
from .soap import (
    DEVICE_INFO_KEYS,
    DEVICE_NS,
    MEDIA_NS,
    PTZ_NS,
    device_get_information_body,
    device_get_services_body,
    device_information_from_root,
    encoder_configs_from_root,
    inject_wsse_header,
    media_get_profiles_body,
    media_get_stream_uri_body,
    media_get_video_encoder_configurations_body,
    parse_device_information,
    parse_presets,
    parse_profiles,
    parse_services,
    parse_soap,
    parse_stream_uri,
    presets_from_root,
    profiles_items_from_root,
    ptz_absolute_move_body,
    ptz_continuous_move_body,
    ptz_get_presets_body,
    ptz_stop_body,
    services_from_root,
    stream_uri_from_root,
)

_STREAM_GROUPS = {
    "main": ("main", "1"),
    "record": ("main", "1"),
    "sub": ("sub", "2"),
    "detect": ("sub", "2"),
    "live": ("sub", "2"),
    "analysis": ("sub", "2"),
    "third": ("third", "3"),
}


def _redact_secrets(text: str, password: str = "") -> str:
    message = str(text or "")
    if not password:
        return message
    for secret in (password, quote(password, safe="")):
        if secret:
            message = message.replace(secret, "[redacted]")
    return message


def _default_ssl_context():
    """Create the default TLS client context, tolerating broken cert stores."""
    try:
        return ssl.create_default_context()
    except (ssl.SSLError, OSError):
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.check_hostname = True
        context.verify_mode = ssl.CERT_REQUIRED
        try:
            context.load_default_certs()
        except (ssl.SSLError, OSError):
            pass
        return context


class OnvifClient:
    """Small SOAP 1.2 ONVIF client for Device, Media, and PTZ services."""

    def __init__(
        self,
        host: str,
        username: str = "",
        password: str = "",
        timeout: float = 5.0,
        port: Optional[int] = None,
        tls: bool = False,
        endpoint: Optional[str] = None,
        auth_mode: str = "digest",
        wsse_digest: bool = False,
    ) -> None:
        raw_host = str(host or "").strip()
        if not raw_host:
            raise OnvifError("ONVIF host is required")
        scheme = "https" if tls else "http"
        default_port = 443 if tls else 80
        path = "/onvif/device_service"
        explicit_port = None
        if "://" in raw_host:
            try:
                parsed = urlsplit(raw_host)
                hostname = parsed.hostname or ""
                explicit_port = parsed.port
            except ValueError:
                raise OnvifError("invalid ONVIF host") from None
            if parsed.scheme not in ("http", "https"):
                raise OnvifError("unsupported ONVIF URL scheme")
            scheme = parsed.scheme
            default_port = 443 if scheme == "https" else 80
            if parsed.path and parsed.path != "/":
                path = parsed.path
        else:
            try:
                parsed = urlsplit("//" + raw_host)
                hostname = parsed.hostname or ""
                explicit_port = parsed.port
            except ValueError:
                raise OnvifError("invalid ONVIF host") from None
        if not hostname:
            raise OnvifError("invalid ONVIF host")
        if port is not None:
            try:
                explicit_port = int(port)
            except (TypeError, ValueError):
                raise OnvifError("invalid ONVIF port") from None
        if explicit_port is not None and not (0 < explicit_port < 65536):
            raise OnvifError("invalid ONVIF port")

        self.host = hostname
        self.port = explicit_port if explicit_port is not None else default_port
        self.tls = scheme == "https"
        self.timeout = float(timeout)
        self._username = str(username or "")
        self._password = str(password or "")
        selected_mode = str(auth_mode or "digest").strip().lower()
        if selected_mode not in ("digest", "wsse", "ws-security", "auto", "none"):
            raise OnvifError("ONVIF auth_mode must be digest, wsse, auto or none")
        if selected_mode == "ws-security":
            selected_mode = "wsse"
        self.auth_mode = selected_mode
        self._wsse_digest = bool(wsse_digest)
        self._services_cache = None  # type: Optional[Dict[str, str]]

        netloc = hostname
        if ":" in netloc and not netloc.startswith("["):
            netloc = "[%s]" % netloc
        if explicit_port is not None and explicit_port != default_port:
            netloc = "%s:%d" % (netloc, explicit_port)
        self.base_url = "%s://%s" % (scheme, netloc)
        if endpoint:
            self.device_url = str(endpoint)
        else:
            self.device_url = self.base_url + path

        self._password_manager = urllib.request.HTTPPasswordMgrWithDefaultRealm()
        if self._username:
            self._password_manager.add_password(
                None, self.base_url + "/", self._username, self._password
            )
            self._password_manager.add_password(
                None, self.device_url, self._username, self._password
            )
        self._allowed_origins = {
            origin
            for origin in (_origin(self.base_url), _origin(self.device_url))
            if origin is not None
        }
        handlers = []
        if self.auth_mode in ("digest", "auto") and self._username:
            handlers.extend(
                [
                    urllib.request.HTTPDigestAuthHandler(self._password_manager),
                    urllib.request.HTTPBasicAuthHandler(self._password_manager),
                ]
            )
        elif not self._username and self.auth_mode != "wsse":
            # No credentials configured: still allow unauthenticated devices.
            pass
        handlers.append(_NoRedirectHandler())
        if self.tls:
            handlers.append(
                urllib.request.HTTPSHandler(context=_default_ssl_context())
            )
        self._opener = urllib.request.build_opener(*handlers)

    def __repr__(self) -> str:
        return "OnvifClient(host=%r, port=%r, tls=%r)" % (
            self.host,
            self.port,
            self.tls,
        )

    def _sanitize(self, text: str) -> str:
        return _redact_secrets(text, self._password)

    def _call(self, url: str, body_xml: str):
        if not url:
            raise OnvifError("ONVIF service URL is missing")
        if not self._username and self.auth_mode == "wsse":
            raise OnvifError("ONVIF WS-Security auth requires a username and password")
        if _origin(url) not in self._allowed_origins:
            raise OnvifError("ONVIF service URL points to a different host")
        if self._username and self.auth_mode == "wsse":
            body_xml = inject_wsse_header(
                str(body_xml),
                self._username,
                self._password,
                digest=self._wsse_digest,
            )
        data = body_xml.encode("utf-8") if isinstance(body_xml, str) else bytes(body_xml)
        headers = {
            "Content-Type": "application/soap+xml; charset=utf-8",
            "Accept": "application/soap+xml, text/xml",
        }
        request = urllib.request.Request(
            url, data=data, headers=headers, method="POST"
        )
        if self._username and self.auth_mode in ("digest", "auto"):
            try:
                self._password_manager.add_password(
                    None, url, self._username, self._password
                )
            except Exception:
                pass
        try:
            response = self._opener.open(request, timeout=self.timeout)
        except urllib.error.HTTPError as exc:
            code = getattr(exc, "code", 0)
            if code == 401:
                raise OnvifError("ONVIF authentication failed (HTTP 401)") from None
            raise OnvifError("ONVIF request failed (HTTP %s)" % code) from None
        except (urllib.error.URLError, OSError, ValueError) as exc:
            reason = getattr(exc, "reason", None) or exc
            message = self._sanitize(str(reason))
            raise OnvifError("ONVIF request failed: %s" % message) from None
        try:
            try:
                payload = response.read(_MAX_RESPONSE_BYTES + 1)
            except TypeError:
                payload = response.read()
            if len(payload) > _MAX_RESPONSE_BYTES:
                raise OnvifError("ONVIF response is too large")
        except OnvifError:
            raise
        except (OSError, ValueError) as exc:
            message = self._sanitize(str(exc))
            raise OnvifError("ONVIF response read failed: %s" % message) from None
        finally:
            close = getattr(response, "close", None)
            if close is not None:
                try:
                    close()
                except Exception:
                    pass
        try:
            return parse_soap(payload)
        except OnvifError as exc:
            message = self._sanitize(str(exc))
            if message == str(exc):
                raise
            raise OnvifError(message) from None

    def services(self) -> Dict[str, str]:
        if self._services_cache is not None:
            return dict(self._services_cache)
        parsed = {}  # type: Dict[str, str]
        try:
            root = self._call(self.device_url, device_get_services_body())
            parsed = services_from_root(root)
        except OnvifError:
            parsed = {}
        if not parsed:
            parsed = {DEVICE_NS: self.device_url}
        self._services_cache = parsed
        return dict(parsed)

    def _service_url(self, kind: str) -> str:
        services = (
            self._services_cache if self._services_cache is not None else self.services()
        )
        if kind == "media":
            exact, fragment = MEDIA_NS, "/media/"
        elif kind == "ptz":
            exact, fragment = PTZ_NS, "/ptz/"
        else:
            return services.get(DEVICE_NS) or self.device_url
        candidate = services.get(exact)
        if candidate:
            return candidate
        for namespace, url in services.items():
            if fragment in namespace and url:
                return url
        return services.get(DEVICE_NS) or self.device_url

    def device_information(self) -> Dict[str, str]:
        root = self._call(self.device_url, device_get_information_body())
        return device_information_from_root(root)

    def profiles(self) -> List[OnvifProfile]:
        media_url = self._service_url("media")
        root = self._call(media_url, media_get_profiles_body())
        items = profiles_items_from_root(root)
        profiles = [profile for profile, _ in items]
        if not profiles:
            return []
        configs = {}  # type: Dict[str, Dict[str, object]]
        try:
            config_root = self._call(
                media_url, media_get_video_encoder_configurations_body()
            )
            configs = encoder_configs_from_root(config_root)
        except OnvifError as exc:
            # Unsupported/faulting enrichment is optional; malformed SOAP is not.
            if str(exc).startswith("malformed"):
                raise
            configs = {}
        if configs:
            for profile, ref_token in items:
                config = configs.get(ref_token) or configs.get(profile.token)
                if not config:
                    continue
                if not profile.encoding:
                    profile.encoding = str(config.get("encoding", ""))
                if not profile.width:
                    profile.width = int(config.get("width", 0) or 0)
                if not profile.height:
                    profile.height = int(config.get("height", 0) or 0)
                if not profile.fps:
                    profile.fps = float(config.get("fps", 0.0) or 0.0)
        return profiles

    def stream_uri(self, profile_token: str) -> str:
        token = str(profile_token or "").strip()
        if not token:
            raise OnvifError("ONVIF profile token is required")
        media_url = self._service_url("media")
        root = self._call(media_url, media_get_stream_uri_body(token))
        return stream_uri_from_root(root)

    def continuous_move(
        self,
        profile_token: str,
        pan: float = 0.0,
        tilt: float = 0.0,
        zoom: float = 0.0,
    ) -> None:
        token = _require_token(profile_token)
        body = ptz_continuous_move_body(token, pan, tilt, zoom)
        self._call(self._service_url("ptz"), body)

    def stop_ptz(
        self,
        profile_token: str,
        pan_tilt: bool = True,
        zoom: bool = True,
    ) -> None:
        token = _require_token(profile_token)
        body = ptz_stop_body(token, bool(pan_tilt), bool(zoom))
        self._call(self._service_url("ptz"), body)

    def absolute_move(
        self,
        profile_token: str,
        pan: float,
        tilt: float,
        zoom: float = 0.0,
    ) -> None:
        token = _require_token(profile_token)
        body = ptz_absolute_move_body(token, pan, tilt, zoom)
        self._call(self._service_url("ptz"), body)

    def presets(self, profile_token: str) -> List[Dict[str, str]]:
        token = _require_token(profile_token)
        root = self._call(self._service_url("ptz"), ptz_get_presets_body(token))
        return presets_from_root(root)


def _require_token(profile_token: str) -> str:
    token = str(profile_token or "").strip()
    if not token:
        raise OnvifError("ONVIF profile token is required")
    return token


def _profile_value(profile, name: str) -> str:
    if isinstance(profile, dict):
        value = profile.get(name, "")
    else:
        value = getattr(profile, name, "")
    return str(value or "")


def _select_profile(profiles, stream: str):
    key = str(stream or "sub").strip().lower()
    if key in _STREAM_GROUPS:
        for keyword in _STREAM_GROUPS[key]:
            for profile in profiles:
                haystack = (
                    _profile_value(profile, "token") + " " + _profile_value(profile, "name")
                ).lower()
                if keyword in haystack:
                    return profile
        if key in ("main", "record"):
            return profiles[0]
        if key in ("sub", "detect", "live", "analysis") and len(profiles) > 1:
            return profiles[1]
        return profiles[0]
    for profile in profiles:
        if _profile_value(profile, "token").lower() == key:
            return profile
    for profile in profiles:
        if _profile_value(profile, "name").lower() == key:
            return profile
    return profiles[0]


def _embed_uri_credentials(uri: str, username: str, password: str) -> str:
    if not username and not password:
        return uri
    if "://" not in uri:
        return uri
    scheme, rest = uri.split("://", 1)
    match = re.match(r"^([^/?#]*)(.*)$", rest, re.S)
    if match is None:
        return uri
    authority, tail = match.group(1), match.group(2)
    if "@" in authority:
        return uri
    userinfo = quote(username or "", safe="")
    if password:
        userinfo = userinfo + ":" + quote(password, safe="")
    return "%s://%s@%s%s" % (scheme, userinfo, authority, tail)


def resolve_onvif_source(
    source: str,
    stream: str = "sub",
    timeout: float = 5.0,
    client_factory: Optional[Callable] = None,
) -> str:
    """Resolve an ``onvif://user:pass@host[:port]`` source to an RTSP URL."""
    text = str(source or "").strip()
    if not text.lower().startswith("onvif://"):
        raise OnvifError("source is not an onvif:// URL")
    try:
        parts = urlsplit(text)
        scheme = parts.scheme.lower()
        hostname = parts.hostname
        port = parts.port
        raw_username = parts.username or ""
        raw_password = parts.password or ""
    except ValueError:
        raise OnvifError("invalid ONVIF source URL") from None
    if scheme != "onvif":
        raise OnvifError("source is not an onvif:// URL")
    if parts.query or parts.fragment:
        raise OnvifError("ONVIF source query parameters are not supported")
    if parts.path not in ("", "/"):
        raise OnvifError("ONVIF source paths are not supported")
    if not hostname:
        raise OnvifError("ONVIF source is missing a host")
    if port is not None and not (0 < port < 65536):
        raise OnvifError("invalid ONVIF port")
    username = unquote(raw_username)
    password = unquote(raw_password)

    try:
        if client_factory is not None:
            client = client_factory(hostname, username, password, timeout)
        else:
            client_cls = _client_class()
            client = client_cls(hostname, username, password, timeout, port=port)
        profiles = list(client.profiles() or [])
        if not profiles:
            raise OnvifError("ONVIF device has no media profiles")
        profile = _select_profile(profiles, stream)
        uri = client.stream_uri(_profile_value(profile, "token"))
        if not uri:
            raise OnvifError("ONVIF returned an empty stream URI")
        return _embed_uri_credentials(str(uri), username, password)
    except OnvifError as exc:
        message = _redact_secrets(str(exc), password)
        if message == str(exc):
            raise
        raise OnvifError(message) from None
    except Exception as exc:
        message = _redact_secrets(str(exc), password) or exc.__class__.__name__
        raise OnvifError("failed to resolve ONVIF source: %s" % message) from None


__all__ = [
    "DEVICE_INFO_KEYS",
    "OnvifClient",
    "parse_device_information",
    "parse_presets",
    "parse_profiles",
    "parse_services",
    "parse_stream_uri",
    "resolve_onvif_source",
]

_DEFAULT_CLIENT_CLASS = OnvifClient
_MAX_RESPONSE_BYTES = 2 * 1024 * 1024


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise OnvifError("ONVIF redirects are refused")


def _origin(url: str):
    try:
        parsed = urlsplit(str(url))
        scheme = parsed.scheme.lower()
        host = (parsed.hostname or "").lower()
        port = parsed.port
        if port is None:
            port = 443 if scheme == "https" else 80
        return (scheme, host, int(port))
    except (ValueError, TypeError):
        return None


def _client_class():
    """Honor monkeypatches of either the package or module OnvifClient."""
    package = sys.modules.get(__package__)
    package_cls = getattr(package, "OnvifClient", None) if package else None
    if OnvifClient is not _DEFAULT_CLIENT_CLASS:
        return OnvifClient
    if package_cls is not None and package_cls is not _DEFAULT_CLIENT_CLASS:
        return package_cls
    return _DEFAULT_CLIENT_CLASS
