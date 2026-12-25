"""Outbound notification channel adapters and message formatting."""

from __future__ import annotations

import datetime
import hashlib
import hmac
import importlib
import ipaddress
import json
import smtplib
import socket
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from email.message import EmailMessage
from typing import Any, Callable, Dict, Optional

from ..config.models import ChannelConfig
from ..core.records import EventType


class ChannelError(ValueError):
    """Raised when an outbound channel target is unsafe or malformed."""


@dataclass
class DeliveryResult:
    status: str
    reason: str = ""
    attempts: int = 0
    error: str = ""


_METADATA_HOSTS = frozenset(
    {"metadata.google.internal", "metadata", "instance-data"}
)
_MAX_ERROR_LENGTH = 200


def _forbidden_address(address, allow_private: bool) -> bool:
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
        if _forbidden_address(address.ipv4_mapped, allow_private):
            return True
    # Cloud metadata endpoints are always denied, even when private LAN
    # notifications are allowed.
    if isinstance(address, ipaddress.IPv4Address):
        if str(address) in ("169.254.169.254", "100.100.100.200"):
            return True
    if isinstance(address, ipaddress.IPv6Address):
        if str(address).lower() in ("fd00:ec2::254",):
            return True
    if address.is_link_local or address.is_unspecified or address.is_multicast:
        return True
    if not allow_private and (
        address.is_private or address.is_loopback or address.is_reserved
    ):
        return True
    return False


def _validate_host(host: str, port: int) -> None:
    cleaned = str(host or "").strip().rstrip(".").lower()
    if not cleaned:
        raise ChannelError("missing_host")
    if cleaned in _METADATA_HOSTS or cleaned.endswith(".metadata.google.internal"):
        raise ChannelError("unsafe_host")
    try:
        address = ipaddress.ip_address(cleaned)
    except ValueError:
        address = None
    if address is not None:
        if _forbidden_address(address, True):
            raise ChannelError("unsafe_address")
        return
    try:
        infos = socket.getaddrinfo(cleaned, int(port), type=socket.SOCK_STREAM)
    except (OSError, UnicodeError):
        infos = []
    for info in infos:
        try:
            raw = str(info[4][0]).split("%", 1)[0]
            resolved = ipaddress.ip_address(raw)
        except (IndexError, TypeError, ValueError):
            continue
        if _forbidden_address(resolved, True):
            raise ChannelError("unsafe_address")


def _read_capped(response, limit: int = 64 * 1024) -> None:
    read = getattr(response, "read", None)
    if not callable(read):
        return
    try:
        try:
            read(limit)
        except TypeError:
            read()
    except Exception:
        pass


def validate_outbound_url(url: str, allow_private: bool = True) -> str:
    """Validate an http(s) target and reject metadata/link-local addresses.

    Hostnames are resolved when possible so a public-looking name cannot point
    at the cloud metadata service. A resolver failure is not fatal: the
    transport resolves the name itself right before connecting.
    """
    if not isinstance(url, str):
        raise ChannelError("invalid_url")
    text = url.strip()
    if not text:
        raise ChannelError("invalid_url")
    if any(ord(char) <= 0x20 or ord(char) == 0x7F for char in text):
        raise ChannelError("invalid_url")
    try:
        parsed = urllib.parse.urlsplit(text)
        scheme = parsed.scheme.lower()
        if scheme not in ("http", "https"):
            raise ChannelError("unsupported_scheme")
        if parsed.username is not None or parsed.password is not None:
            raise ChannelError("credentials_not_allowed")
        host = parsed.hostname
        port = parsed.port
    except ChannelError:
        raise
    except ValueError:
        raise ChannelError("invalid_url")
    if not host:
        raise ChannelError("missing_host")
    host = host.rstrip(".").lower()
    if not host:
        raise ChannelError("missing_host")
    if host in _METADATA_HOSTS or host.endswith(".metadata.google.internal"):
        raise ChannelError("unsafe_host")

    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        address = None
    if address is not None:
        if _forbidden_address(address, allow_private):
            raise ChannelError("unsafe_address")
        return text

    service_port = port or (443 if scheme == "https" else 80)
    try:
        infos = socket.getaddrinfo(
            host, service_port, type=socket.SOCK_STREAM
        )
    except (OSError, UnicodeError):
        infos = []
    for info in infos:
        try:
            sockaddr = info[4]
            raw = str(sockaddr[0]).split("%", 1)[0]
            resolved = ipaddress.ip_address(raw)
        except (IndexError, TypeError, ValueError):
            continue
        if _forbidden_address(resolved, allow_private):
            raise ChannelError("unsafe_address")
    return text


class OutboundRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Reject unsafe, downgrading or cross-origin redirects."""

    def __init__(self, allow_private: bool = True) -> None:
        self._allow_private = allow_private

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        try:
            target = urllib.parse.urljoin(req.full_url, newurl)
            validate_outbound_url(target, allow_private=self._allow_private)
            before = urllib.parse.urlsplit(req.full_url)
            after = urllib.parse.urlsplit(target)
            if before.scheme.lower() == "https" and after.scheme.lower() != "https":
                raise ChannelError("https_downgrade_redirect")
            if (before.scheme.lower(), before.netloc.lower()) != (
                after.scheme.lower(),
                after.netloc.lower(),
            ):
                raise ChannelError("cross_origin_redirect")
        except (ChannelError, ValueError) as err:
            raise urllib.error.URLError("unsafe_redirect: %s" % err)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _build_opener(allow_private: bool = True):
    return urllib.request.build_opener(
        OutboundRedirectHandler(allow_private=allow_private)
    )


def _config_secrets(config: ChannelConfig):
    values = [
        getattr(config, "secret", ""),
        getattr(config, "smtp_password", ""),
        getattr(config, "mqtt_password", ""),
        getattr(config, "ntfy_token", ""),
        getattr(config, "telegram_token", ""),
    ]
    headers = getattr(config, "headers", None) or {}
    if isinstance(headers, dict):
        values.extend(headers.values())
    return tuple(str(value) for value in values if value not in (None, ""))


def _sanitize(text: Any, secrets=()) -> str:
    value = "" if text is None else str(text)
    for secret in secrets:
        if secret:
            value = value.replace(str(secret), "***")
    value = value.replace("\r", " ").replace("\n", " ")
    if len(value) > _MAX_ERROR_LENGTH:
        value = value[: _MAX_ERROR_LENGTH - 3] + "..."
    return value


def _header_text(value: Any) -> str:
    text = str(value if value is not None else "")
    text = text.replace("\r", " ").replace("\n", " ")
    return text.encode("ascii", "replace").decode("ascii")


def _wait(sleep: Callable[[float], Any], delay: float) -> None:
    try:
        sleep(max(0.0, float(delay)))
    except Exception:
        pass


def _json_body(message: Dict[str, Any]) -> bytes:
    return json.dumps(
        message or {}, sort_keys=True, separators=(",", ":"), default=str
    ).encode("utf-8")


def _close_response(response) -> None:
    close = getattr(response, "close", None)
    if callable(close):
        try:
            close()
        except Exception:
            pass


def _http_request(
    opener,
    request,
    config: ChannelConfig,
    sleep: Callable[[float], Any],
    secrets=(),
) -> DeliveryResult:
    retries = max(0, int(getattr(config, "retries", 0) or 0))
    timeout = float(getattr(config, "timeout_s", 10.0) or 10.0)
    backoff = float(getattr(config, "backoff_s", 0.0) or 0.0)
    total = retries + 1
    attempts = 0
    last_reason = "error"
    last_error = "delivery failed"
    for attempt in range(1, total + 1):
        attempts = attempt
        try:
            response = opener.open(request, timeout=timeout)
        except urllib.error.HTTPError as err:
            code = getattr(err, "code", 0)
            last_reason = "http_%s" % code
            last_error = "HTTP %s" % code
            _close_response(err)
        except urllib.error.URLError as err:
            reason = getattr(err, "reason", err)
            last_reason = "error"
            if isinstance(reason, (socket.timeout, TimeoutError)):
                last_error = "timeout"
            else:
                last_error = _sanitize("URLError: %s" % reason, secrets)
        except (socket.timeout, TimeoutError):
            last_reason = "error"
            last_error = "timeout"
        except ChannelError as err:
            last_reason = "error"
            last_error = _sanitize(str(err) or "invalid_url", secrets)
        except Exception as err:
            last_reason = "error"
            last_error = _sanitize(
                "%s: %s" % (type(err).__name__, err), secrets
            )
        else:
            status = getattr(response, "status", None)
            if status is None:
                getcode = getattr(response, "getcode", None)
                status = getcode() if callable(getcode) else 200
            _read_capped(response)
            _close_response(response)
            try:
                code = int(status or 0)
            except (TypeError, ValueError):
                code = 0
            if 200 <= code < 300:
                return DeliveryResult("delivered", "", attempts, "")
            last_reason = "http_%d" % code if code else "error"
            last_error = "HTTP %d" % code if code else "invalid response"
        if attempt < total:
            _wait(sleep, backoff * (2 ** (attempt - 1)))
    return DeliveryResult("failed", last_reason, attempts, last_error)


class _HttpAdapter:
    def __init__(
        self,
        sleep: Callable[[float], Any] = time.sleep,
        opener_factory: Optional[Callable[[], Any]] = None,
    ) -> None:
        self._sleep = sleep
        self._opener_factory = opener_factory
        self._opener = None

    def _get_opener(self):
        if self._opener is None:
            if self._opener_factory is not None:
                self._opener = self._opener_factory()
            else:
                self._opener = _build_opener()
        return self._opener


class WebhookChannel(_HttpAdapter):
    def send(self, config: ChannelConfig, message: Dict[str, Any]) -> DeliveryResult:
        if not str(config.url or "").strip():
            return DeliveryResult("unavailable", "missing_config")
        try:
            url = validate_outbound_url(config.url)
        except ChannelError as err:
            return DeliveryResult("failed", str(err) or "invalid_url", 0, str(err))
        method = str(config.method or "POST").strip().upper()
        if method not in ("POST", "PUT"):
            return DeliveryResult("failed", "unsupported_method", 0, "unsupported_method")
        secrets = _config_secrets(config)
        try:
            body = _json_body(message)
        except (TypeError, ValueError) as err:
            error = _sanitize(str(err), secrets)
            return DeliveryResult("failed", "invalid_payload", 0, error)
        headers: Dict[str, str] = {
            "Content-Type": "application/json",
            "User-Agent": "Vigil",
        }
        for key, value in (config.headers or {}).items():
            if key is None:
                continue
            headers[str(key)] = _header_text(value)
        if config.secret:
            digest = hmac.new(
                str(config.secret).encode("utf-8"), body, hashlib.sha256
            ).hexdigest()
            headers["X-Vigil-Signature"] = "sha256=%s" % digest
        request = urllib.request.Request(
            url, data=body, headers=headers, method=method
        )
        try:
            opener = self._get_opener()
        except Exception as err:
            error = _sanitize("%s: %s" % (type(err).__name__, err), secrets)
            return DeliveryResult("failed", "error", 0, error)
        return _http_request(opener, request, config, self._sleep, secrets)


class NtfyChannel(_HttpAdapter):
    def send(self, config: ChannelConfig, message: Dict[str, Any]) -> DeliveryResult:
        base = str(config.ntfy_url or "").strip().rstrip("/")
        topic = str(config.ntfy_topic or "").strip().lstrip("/")
        if not base or not topic:
            return DeliveryResult("unavailable", "missing_config")
        url = base + "/" + urllib.parse.quote(topic, safe="/")
        try:
            url = validate_outbound_url(url)
        except ChannelError as err:
            return DeliveryResult("failed", str(err) or "invalid_url", 0, str(err))
        secrets = _config_secrets(config)
        try:
            body = _json_body(message)
        except (TypeError, ValueError) as err:
            error = _sanitize(str(err), secrets)
            return DeliveryResult("failed", "invalid_payload", 0, error)
        title = _header_text(message.get("title") or "Vigil")
        priority = (
            "high"
            if message.get("watchlist") or message.get("role_alert")
            else "default"
        )
        headers: Dict[str, str] = {
            "Content-Type": "application/json",
            "User-Agent": "Vigil",
            "Title": title,
            "Priority": priority,
        }
        if config.ntfy_token:
            headers["Authorization"] = "Bearer %s" % config.ntfy_token
        request = urllib.request.Request(
            url, data=body, headers=headers, method="POST"
        )
        try:
            opener = self._get_opener()
        except Exception as err:
            error = _sanitize("%s: %s" % (type(err).__name__, err), secrets)
            return DeliveryResult("failed", "error", 0, error)
        return _http_request(opener, request, config, self._sleep, secrets)


class TelegramChannel(_HttpAdapter):
    def send(self, config: ChannelConfig, message: Dict[str, Any]) -> DeliveryResult:
        token = str(config.telegram_token or "").strip()
        chat_id = str(config.telegram_chat_id or "").strip()
        if not token or not chat_id:
            return DeliveryResult("unavailable", "missing_config")
        secrets = _config_secrets(config)
        url = "https://api.telegram.org/bot%s/sendMessage" % token
        title = str(message.get("title") or "Vigil")
        body = str(message.get("body") or "")
        text = message.get("text") or ("%s\n%s" % (title, body)).strip()
        try:
            data = urllib.parse.urlencode(
                {"chat_id": chat_id, "text": str(text)}
            ).encode("utf-8")
        except Exception as err:
            error = _sanitize(str(err), secrets)
            return DeliveryResult("failed", "invalid_payload", 0, error)
        request = urllib.request.Request(
            url,
            data=data,
            headers={
                "Content-Type": "application/x-www-form-urlencoded",
                "User-Agent": "Vigil",
            },
            method="POST",
        )
        try:
            opener = self._get_opener()
        except Exception as err:
            error = _sanitize("%s: %s" % (type(err).__name__, err), secrets)
            return DeliveryResult("failed", "error", 0, error)
        return _http_request(opener, request, config, self._sleep, secrets)


class SmtpChannel:
    def __init__(self, sleep: Callable[[float], Any] = time.sleep) -> None:
        self._sleep = sleep

    def send(self, config: ChannelConfig, message: Dict[str, Any]) -> DeliveryResult:
        host = str(config.smtp_host or "").strip()
        recipients = [
            str(value).strip()
            for value in (config.smtp_to or [])
            if str(value).strip()
        ]
        if not host or not recipients:
            return DeliveryResult("unavailable", "missing_config")
        sender = str(
            config.smtp_from or config.smtp_user or "vigil@localhost"
        ).strip()
        secrets = _config_secrets(config)
        try:
            email = EmailMessage()
            email["Subject"] = _header_text(message.get("title") or "Vigil")
            email["From"] = sender
            email["To"] = ", ".join(recipients)
            body = message.get("body")
            if body is None:
                body = message.get("text") or ""
            email.set_content(str(body))
        except Exception as err:
            error = _sanitize(str(err), secrets)
            return DeliveryResult("failed", "invalid_message", 0, error)

        port = int(config.smtp_port or 587)
        try:
            _validate_host(host, port)
        except ChannelError as err:
            return DeliveryResult("failed", "unsafe_host", 0, str(err))
        tls_context = None
        if bool(config.smtp_tls):
            try:
                tls_context = ssl.create_default_context()
            except Exception:
                try:
                    import certifi

                    tls_context = ssl.create_default_context(cafile=certifi.where())
                except Exception:
                    tls_context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
                    tls_context.check_hostname = True
                    tls_context.verify_mode = ssl.CERT_REQUIRED
        use_ssl = bool(config.smtp_tls) and (
            port == 465 or not bool(config.smtp_starttls)
        )
        use_starttls = (
            bool(config.smtp_tls) and bool(config.smtp_starttls) and not use_ssl
        )
        retries = max(0, int(config.retries or 0))
        total = retries + 1
        backoff = float(config.backoff_s or 0.0)
        timeout = float(config.timeout_s or 10.0)
        attempts = 0
        last_reason = "smtp_error"
        last_error = "SMTP delivery failed"
        for attempt in range(1, total + 1):
            attempts = attempt
            server = None
            try:
                if use_ssl:
                    try:
                        server = smtplib.SMTP_SSL(
                            host, port, timeout=timeout, context=tls_context
                        )
                    except TypeError:
                        # Minimal test doubles may not accept context; real
                        # smtplib.SMTP_SSL always does.
                        server = smtplib.SMTP_SSL(host, port, timeout=timeout)
                else:
                    server = smtplib.SMTP(host, port, timeout=timeout)
                if use_starttls:
                    if tls_context is not None:
                        try:
                            server.starttls(context=tls_context)
                        except TypeError:
                            server.starttls()
                    else:
                        server.starttls()
                if config.smtp_user:
                    server.login(
                        str(config.smtp_user), str(config.smtp_password or "")
                    )
                server.send_message(email)
            except (smtplib.SMTPException, OSError, TimeoutError) as err:
                if isinstance(err, (socket.timeout, TimeoutError)):
                    last_reason = "timeout"
                elif isinstance(err, smtplib.SMTPAuthenticationError):
                    last_reason = "smtp_auth"
                else:
                    last_reason = "smtp_error"
                last_error = _sanitize(
                    "%s: %s" % (type(err).__name__, err), secrets
                )
            except Exception as err:
                last_reason = "error"
                last_error = _sanitize(
                    "%s: %s" % (type(err).__name__, err), secrets
                )
            else:
                return DeliveryResult("delivered", "", attempts, "")
            finally:
                if server is not None:
                    try:
                        server.quit()
                    except Exception:
                        pass
            if attempt < total:
                _wait(self._sleep, backoff * (2 ** (attempt - 1)))
        return DeliveryResult("failed", last_reason, attempts, last_error)


class MqttChannel:
    _discovery_lock = threading.Lock()
    _discovery_sent = set()

    def __init__(self, sleep: Callable[[float], Any] = time.sleep) -> None:
        self._sleep = sleep

    def send(self, config: ChannelConfig, message: Dict[str, Any]) -> DeliveryResult:
        host = str(config.mqtt_host or "").strip()
        topic = str(config.mqtt_topic or "").strip()
        if not host or not topic:
            return DeliveryResult("unavailable", "missing_config")
        try:
            _validate_host(host, int(config.mqtt_port or 1883))
        except ChannelError as err:
            return DeliveryResult("failed", "unsafe_host", 0, str(err))
        try:
            mqtt_client = importlib.import_module("paho.mqtt.client")
        except ImportError:
            return DeliveryResult("unavailable", "mqtt_dependency_missing", 0, "")
        secrets = _config_secrets(config)
        try:
            payload = json.dumps(
                message or {},
                sort_keys=True,
                separators=(",", ":"),
                default=str,
            )
        except (TypeError, ValueError) as err:
            error = _sanitize(str(err), secrets)
            return DeliveryResult("failed", "invalid_payload", 0, error)
        channel_key = str(config.id or "mqtt")
        discovery_topic = "homeassistant/sensor/vigil_%s/config" % channel_key
        discovery_payload = json.dumps(
            {
                "name": "Vigil %s" % channel_key,
                "unique_id": "vigil_%s" % channel_key,
                "state_topic": topic,
                "icon": "mdi:cctv",
            },
            sort_keys=True,
            separators=(",", ":"),
        )
        retries = max(0, int(config.retries or 0))
        total = retries + 1
        backoff = float(config.backoff_s or 0.0)
        timeout = float(config.timeout_s or 10.0)
        attempts = 0
        last_reason = "mqtt_error"
        last_error = "MQTT publish failed"
        for attempt in range(1, total + 1):
            attempts = attempt
            client = None
            want_discovery = False
            try:
                client = mqtt_client.Client()
                if config.mqtt_username:
                    client.username_pw_set(
                        str(config.mqtt_username), str(config.mqtt_password or "")
                    )
                client.connect(host, int(config.mqtt_port or 1883))
                loop_start = getattr(client, "loop_start", None)
                if callable(loop_start):
                    loop_start()
                if config.ha_discovery:
                    with self._discovery_lock:
                        want_discovery = channel_key not in self._discovery_sent
                if want_discovery:
                    client.publish(
                        discovery_topic,
                        discovery_payload,
                        qos=1,
                        retain=True,
                    )
                info = client.publish(topic, payload, qos=1)
                rc = getattr(info, "rc", 0)
                if rc not in (0, None):
                    raise OSError("mqtt publish rc=%s" % rc)
                wait = getattr(info, "wait_for_publish", None)
                if callable(wait):
                    try:
                        wait(timeout=timeout)
                    except TypeError:
                        wait()
                if want_discovery:
                    with self._discovery_lock:
                        self._discovery_sent.add(channel_key)
            except Exception as err:
                if isinstance(err, (socket.timeout, TimeoutError)):
                    last_reason = "timeout"
                else:
                    last_reason = "mqtt_error"
                last_error = _sanitize(
                    "%s: %s" % (type(err).__name__, err), secrets
                )
            else:
                return DeliveryResult("delivered", "", attempts, "")
            finally:
                if client is not None:
                    loop_stop = getattr(client, "loop_stop", None)
                    if callable(loop_stop):
                        try:
                            loop_stop()
                        except Exception:
                            pass
                    disconnect = getattr(client, "disconnect", None)
                    if callable(disconnect):
                        try:
                            disconnect()
                        except Exception:
                            pass
            if attempt < total:
                _wait(self._sleep, backoff * (2 ** (attempt - 1)))
        return DeliveryResult("failed", last_reason, attempts, last_error)


def dispatch_channel(
    config: ChannelConfig,
    message: Dict[str, Any],
    sleep: Callable[[float], Any] = time.sleep,
    opener_factory: Optional[Callable[[], Any]] = None,
) -> DeliveryResult:
    """Deliver one message through one channel. Never raises."""
    if not getattr(config, "enabled", True):
        return DeliveryResult("disabled", "disabled", 0, "")
    channel_type = str(getattr(config, "type", "") or "").strip().lower()
    if channel_type == "desktop":
        return DeliveryResult("skipped", "desktop_handled_separately", 0, "")
    try:
        if channel_type == "webhook":
            adapter = WebhookChannel(sleep=sleep, opener_factory=opener_factory)
        elif channel_type == "ntfy":
            adapter = NtfyChannel(sleep=sleep, opener_factory=opener_factory)
        elif channel_type == "telegram":
            adapter = TelegramChannel(sleep=sleep, opener_factory=opener_factory)
        elif channel_type == "smtp":
            adapter = SmtpChannel(sleep=sleep)
        elif channel_type == "mqtt":
            adapter = MqttChannel(sleep=sleep)
        else:
            return DeliveryResult("unavailable", "unknown_channel_type", 0, "")
        return adapter.send(config, message or {})
    except ChannelError as err:
        reason = str(err) or "invalid_url"
        return DeliveryResult(
            "failed", reason, 0, _sanitize(reason, _config_secrets(config))
        )
    except Exception as err:
        error = _sanitize(
            "%s: %s" % (type(err).__name__, err), _config_secrets(config)
        )
        return DeliveryResult("failed", "error", 0, error)


def _lookup(mapping: Optional[Dict[Any, Any]], key: Any) -> Any:
    if not mapping or key is None:
        return None
    try:
        if key in mapping:
            return mapping[key]
    except TypeError:
        pass
    text = str(key)
    try:
        if text in mapping:
            return mapping[text]
    except TypeError:
        pass
    return None


def build_message(
    record,
    names: Optional[Dict[Any, str]],
    people_meta: Optional[Dict[Any, dict]],
    camera_name: Optional[str] = None,
    link_base: str = "",
) -> Dict[str, Any]:
    """Build a small, secret-free event payload for outbound channels."""
    names = names or {}
    people_meta = people_meta or {}
    camera = str(
        camera_name
        or str(record.camera_id or "").replace("_", " ").replace("-", " ")
    )
    person_id = record.person_id
    meta: Dict[str, Any] = {}
    if person_id is not None:
        found = _lookup(people_meta, person_id)
        if isinstance(found, dict):
            meta = found
    name = str(meta.get("name") or "").strip()
    if person_id is not None and not name:
        fallback = _lookup(names, person_id)
        name = str(fallback).strip() if fallback else "Person %d" % int(person_id)
    alias = str(meta.get("alias") or "").strip()
    role = str(meta.get("role") or "").strip().lower()
    role_alert = bool(meta.get("role_alert"))
    if "role_alert" not in meta:
        role_alert = role == "blocked"
    watchlist = bool(meta.get("watchlist")) or role_alert
    suffix = " (%s)" % alias if alias and alias.lower() != name.lower() else ""

    event_type = record.type
    title = ""
    body = ""
    if event_type == EventType.KNOWN_FACE and person_id is not None:
        if watchlist:
            if role_alert:
                label = str(meta.get("role_label") or "").strip()
                if not label:
                    label = "Blocked" if role == "blocked" else "Alert"
            else:
                label = "Watchlist"
            title = "Vigil alert: %s" % name
            body = "%s alert: %s%s was recognised at %s." % (
                label,
                name,
                suffix,
                camera,
            )
        else:
            title = "Vigil: %s" % name
            body = "%s%s was recognised at %s." % (name, suffix, camera)
    elif event_type == EventType.STRANGER:
        title = "Vigil: unknown person"
        body = "Someone unknown was seen at %s." % camera
    elif event_type == EventType.MOTION:
        title = "Vigil: motion"
        body = "Motion was detected at %s." % camera
    elif event_type == EventType.CAMERA_OFFLINE:
        title = "Vigil: camera offline"
        body = "Camera %s went offline." % camera
    elif event_type == EventType.CAMERA_ONLINE:
        title = "Vigil: camera online"
        body = "Camera %s is back online." % camera
    elif event_type == EventType.UNCERTAIN_FACE:
        title = "Vigil: uncertain face"
        body = "An uncertain face was seen at %s." % camera
    else:
        label = str(event_type or "event").replace("_", " ")
        title = "Vigil: %s" % label
        body = "%s event at %s." % (label[:1].upper() + label[1:], camera)

    if person_id is not None:
        person = name
    elif event_type in (EventType.STRANGER, EventType.UNCERTAIN_FACE):
        person = "Unknown"
    else:
        person = ""

    ts = record.ts_start
    try:
        stamp = float(ts)
        utc = datetime.datetime.fromtimestamp(
            stamp, tz=datetime.timezone.utc
        )
        local = datetime.datetime.fromtimestamp(stamp).astimezone()
        ts_utc = utc.strftime("%Y-%m-%dT%H:%M:%SZ")
        ts_local = local.isoformat(timespec="seconds")
    except (TypeError, ValueError, OSError, OverflowError):
        ts_utc = str(ts or "")
        ts_local = str(ts or "")

    link = ""
    if str(link_base or "").strip():
        link = str(link_base).strip().rstrip("/") + "/events"

    return {
        "event_type": event_type,
        "camera_id": record.camera_id,
        "camera": camera,
        "person_id": person_id,
        "person": person,
        "role": role,
        "role_alert": role_alert,
        "watchlist": watchlist,
        "score": record.score,
        "zone": record.zone,
        "ts_start": record.ts_start,
        "ts_utc": ts_utc,
        "ts_local": ts_local,
        "title": title,
        "body": body,
        "text": "%s\n%s" % (title, body),
        "link": link,
    }
