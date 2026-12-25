"""Camera stream secrets, encrypted at rest.

A camera URL can carry a username and password. The TOML config must not hold
that password in plain text, so the source moves to a small encrypted store and
the config keeps the token ``vault`` instead. On Windows the store uses DPAPI,
which ties the ciphertext to the current user account. Everywhere else it uses
Fernet with a key file next to the store.

The store is keyed by camera id, so resolving is a direct lookup. The live
config object keeps the plaintext source in memory for the capture thread, and
``save_config`` encrypts it again on the way out.
"""

from __future__ import annotations

import base64
import ctypes
import json
import logging
import os
import re
import sys
import tempfile
import threading
from pathlib import Path
from typing import Dict, Optional
from urllib.parse import parse_qsl, urlsplit

from .config.models import VigilConfig

log = logging.getLogger(__name__)

VAULT_SOURCE = "vault"
STORE_NAME = "secrets.json"
KEY_NAME = "secrets.key"
STORE_VERSION = 1

_CREDENTIAL_URL = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*://[^/@\s]+:[^/@\s]+@")


class SecretError(RuntimeError):
    """The secret store cannot be read, decrypted, or written."""


def _credential_query(query: str) -> bool:
    for key, _value in parse_qsl(query, keep_blank_values=True):
        if re.search(
            r"(?i)(pass|pwd|token|secret|key|auth|login|user|account|session|credential|signature)",
            key,
        ):
            return True
    return False


def has_credentials(source: str) -> bool:
    """True when a source line embeds a username/password or query secret."""
    for line in str(source).splitlines():
        text = line.strip()
        if not text:
            continue
        if _CREDENTIAL_URL.match(text):
            return True
        if "://" not in text:
            continue
        try:
            parsed = urlsplit(text)
        except ValueError:
            # Malformed URL: if it has userinfo before the path, protect it.
            authority = text.split("://", 1)[1].split("/", 1)[0]
            if ":" in authority.split("@", 1)[0] or _credential_query(
                authority.partition("?")[2]
            ):
                return True
            continue
        if parsed.password is not None:
            return True
        if "@" in parsed.netloc:
            # A username alone is still identity information; keep userinfo
            # out of plaintext config rather than trying to decide which
            # servers treat the username as sensitive.
            return True
        if parsed.query and _credential_query(parsed.query):
            return True
    return False


# -- Windows DPAPI -----------------------------------------------------


if sys.platform == "win32":  # pragma: no branch - the fallback covers other OSes

    class _DataBlob(ctypes.Structure):
        _fields_ = [
            ("cbData", ctypes.c_uint32),
            ("pbData", ctypes.POINTER(ctypes.c_byte)),
        ]

    _crypt32 = ctypes.windll.crypt32
    _kernel32 = ctypes.windll.kernel32
    _crypt32.CryptProtectData.argtypes = [
        ctypes.POINTER(_DataBlob),
        ctypes.c_wchar_p,
        ctypes.POINTER(_DataBlob),
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_uint32,
        ctypes.POINTER(_DataBlob),
    ]
    _crypt32.CryptProtectData.restype = ctypes.c_bool
    _crypt32.CryptUnprotectData.argtypes = [
        ctypes.POINTER(_DataBlob),
        ctypes.POINTER(ctypes.c_wchar_p),
        ctypes.POINTER(_DataBlob),
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_uint32,
        ctypes.POINTER(_DataBlob),
    ]
    _crypt32.CryptUnprotectData.restype = ctypes.c_bool
    _kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    _kernel32.LocalFree.restype = ctypes.c_void_p
    _CRYPTPROTECT_UI_FORBIDDEN = 0x01


def _to_blob(payload: bytes):
    buffer = ctypes.create_string_buffer(payload, len(payload))
    blob = _DataBlob(
        len(payload), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_byte))
    )
    return blob, buffer


def _dpapi_protect(payload: bytes) -> bytes:
    source, source_buffer = _to_blob(payload)
    target = _DataBlob()
    ok = _crypt32.CryptProtectData(
        ctypes.byref(source),
        "Vigil camera secret",
        None,
        None,
        None,
        _CRYPTPROTECT_UI_FORBIDDEN,
        ctypes.byref(target),
    )
    del source_buffer
    if not ok:
        raise SecretError("DPAPI could not encrypt the camera secret")
    try:
        return ctypes.string_at(target.pbData, target.cbData)
    finally:
        _kernel32.LocalFree(target.pbData)


def _dpapi_unprotect(payload: bytes) -> bytes:
    source, source_buffer = _to_blob(payload)
    target = _DataBlob()
    description = ctypes.c_wchar_p()
    ok = _crypt32.CryptUnprotectData(
        ctypes.byref(source),
        ctypes.byref(description),
        None,
        None,
        None,
        _CRYPTPROTECT_UI_FORBIDDEN,
        ctypes.byref(target),
    )
    del source_buffer
    if not ok:
        raise SecretError("DPAPI could not decrypt the camera secret")
    try:
        if description:
            _kernel32.LocalFree(ctypes.cast(description, ctypes.c_void_p))
        return ctypes.string_at(target.pbData, target.cbData)
    finally:
        _kernel32.LocalFree(target.pbData)


# -- Fernet fallback ---------------------------------------------------


def _chmod(path: Path, mode: int) -> None:
    try:
        os.chmod(path, mode)
    except OSError:
        pass


def _require_private(path: Path, label: str) -> None:
    if os.name == "nt":
        return
    try:
        mode = os.stat(path).st_mode & 0o777
    except OSError as err:
        raise SecretError("cannot stat %s: %s" % (label, err)) from err
    if mode & 0o077:
        raise SecretError(
            "%s has permissive mode %04o; expected a private mode" % (label, mode)
        )


def _fernet(key_path: Path):
    from cryptography.fernet import Fernet

    if not key_path.exists():
        key_path.parent.mkdir(parents=True, exist_ok=True)
        _chmod(key_path.parent, 0o700)
        try:
            descriptor = os.open(
                str(key_path),
                os.O_WRONLY | os.O_CREAT | os.O_EXCL,
                0o600,
            )
        except FileExistsError:
            pass
        else:
            with os.fdopen(descriptor, "wb") as handle:
                handle.write(Fernet.generate_key())
    _chmod(key_path.parent, 0o700)
    _require_private(key_path.parent, "secret store directory")
    _chmod(key_path, 0o600)
    _require_private(key_path, "secret key")
    return Fernet(key_path.read_bytes().strip())


class SecretStore:
    """A JSON map of camera id to encrypted source text."""

    def __init__(self, root: Path, scheme: Optional[str] = None) -> None:
        self.root = Path(root)
        self.path = self.root / STORE_NAME
        self.key_path = self.root / KEY_NAME
        self.scheme = scheme or ("dpapi" if sys.platform == "win32" else "fernet")
        if self.scheme == "dpapi" and sys.platform != "win32":
            raise SecretError("DPAPI secrets are only available on Windows")
        self._entries: Dict[str, str] = {}
        self._loaded = False
        self._lock = threading.RLock()

    def _load(self) -> None:
        with self._lock:
            self._load_locked()

    def _load_locked(self) -> None:
        if self._loaded:
            return
        if not self.path.exists():
            self._loaded = True
            return
        _chmod(self.root, 0o700)
        _require_private(self.root, "secret store directory")
        _chmod(self.path, 0o600)
        _require_private(self.path, "secrets store")
        try:
            document = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as err:
            raise SecretError("cannot read %s: %s" % (self.path, err)) from err
        if not isinstance(document, dict):
            raise SecretError("%s is not a JSON object" % self.path)
        if document.get("version") != STORE_VERSION:
            raise SecretError("%s has an unknown version" % self.path)
        if document.get("scheme") not in (None, self.scheme):
            raise SecretError(
                "%s was written with a different encryption scheme" % self.path
            )
        entries = document.get("entries")
        if not isinstance(entries, dict):
            raise SecretError("%s has no entries table" % self.path)
        self._entries = {
            str(key): str(value) for key, value in entries.items()
        }
        self._loaded = True

    def _save(self) -> None:
        with self._lock:
            self._save_locked()

    def _save_locked(self) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        _chmod(self.root, 0o700)
        _require_private(self.root, "secret store directory")
        document = {
            "version": STORE_VERSION,
            "scheme": self.scheme,
            "entries": self._entries,
        }
        descriptor, temporary_name = tempfile.mkstemp(
            prefix=self.path.name + ".", suffix=".tmp", dir=str(self.root)
        )
        temporary = Path(temporary_name)
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                handle.write(json.dumps(document, indent=2))
                handle.flush()
                os.fsync(handle.fileno())
            _chmod(temporary, 0o600)
            temporary.replace(self.path)
            _chmod(self.path, 0o600)
            _require_private(self.path, "secrets store")
        finally:
            if temporary.exists():
                try:
                    temporary.unlink()
                except OSError:
                    pass

    def _encrypt(self, payload: bytes) -> bytes:
        if self.scheme == "dpapi":
            return _dpapi_protect(payload)
        return _fernet(self.key_path).encrypt(payload)

    def _decrypt(self, payload: bytes) -> bytes:
        if self.scheme == "dpapi":
            return _dpapi_unprotect(payload)
        return _fernet(self.key_path).decrypt(payload)

    def set(self, key: str, value: str) -> None:
        with self._lock:
            self._load_locked()
            sealed = self._encrypt(str(value).encode("utf-8"))
            self._entries[str(key)] = base64.b64encode(sealed).decode("ascii")
            self._save_locked()

    def get(self, key: str) -> Optional[str]:
        with self._lock:
            self._load_locked()
            sealed = self._entries.get(str(key))
        if sealed is None:
            return None
        try:
            return self._decrypt(base64.b64decode(sealed)).decode("utf-8")
        except SecretError:
            raise
        except Exception as err:
            raise SecretError("cannot decrypt the secret for %s: %s" % (key, err))

    def delete(self, key: str) -> bool:
        with self._lock:
            self._load_locked()
            if self._entries.pop(str(key), None) is None:
                return False
            self._save_locked()
            return True

    def keys(self) -> list:
        with self._lock:
            self._load_locked()
            return sorted(self._entries)


CHANNEL_SECRET_FIELDS = (
    "secret",
    "smtp_password",
    "mqtt_password",
    "ntfy_token",
    "telegram_token",
)
CHANNEL_VAULT_PREFIX = "vault:"


_SENSITIVE_HEADER_HINTS = ("auth", "token", "key", "secret", "cookie")


def _channel_key(index: int, channel, field_name: str) -> str:
    identity = channel.id or ("channel-%d" % (index + 1))
    return "channel:%s:%s" % (identity, field_name)


def _channel_header_key(index: int, channel, header_name: str) -> str:
    identity = channel.id or ("channel-%d" % (index + 1))
    return "channel:%s:header:%s" % (identity, header_name)


def _profile_channel_key(profile_name: str, index: int, channel_name: str, field_name: str) -> str:
    identity = channel_name or ("channel-%d" % (index + 1))
    return "profile:%s:channel:%s:%s" % (profile_name, identity, field_name)


def _profile_channel_header_key(profile_name: str, index: int, channel_name: str, header_name: str) -> str:
    identity = channel_name or ("channel-%d" % (index + 1))
    return "profile:%s:channel:%s:header:%s" % (profile_name, identity, header_name)


def _profile_channels(config: VigilConfig):
    """Yield (profile_name, index, channel_dict) for profile notification overrides."""
    for profile_name, profile in sorted((config.profiles or {}).items()):
        section = getattr(profile, "notifications", None)
        if not isinstance(section, dict):
            continue
        channels = section.get("channels")
        if not isinstance(channels, list):
            continue
        for index, channel in enumerate(channels):
            if isinstance(channel, dict):
                yield profile_name, index, channel


def _sensitive_header(name: str) -> bool:
    lowered = str(name or "").lower()
    return any(token in lowered for token in _SENSITIVE_HEADER_HINTS)


def resolve_camera_sources(config: VigilConfig, store: SecretStore) -> int:
    """Replace ``vault`` sources with their decrypted value, in place.

    Also resolves vault references in notification-channel secret fields. Only
    the channel-scoped key generated for that exact channel/field is accepted,
    so a channel cannot reference camera credentials or unrelated vault keys.
    The return value counts resolved camera sources for backwards compatibility.
    """
    resolved = 0
    for camera in config.cameras:
        if camera.source != VAULT_SOURCE:
            continue
        secret = store.get(camera.id)
        if not secret:
            log.warning(
                "no stored secret for camera %s", camera.id,
                extra={"event": "secrets.missing", "camera_id": camera.id},
            )
            continue
        camera.source = secret
        resolved += 1
    for index, channel in enumerate(config.notifications.channels):
        for field_name in CHANNEL_SECRET_FIELDS:
            value = getattr(channel, field_name, "")
            if not isinstance(value, str) or not value.startswith(CHANNEL_VAULT_PREFIX):
                continue
            key = value[len(CHANNEL_VAULT_PREFIX) :]
            expected = _channel_key(index, channel, field_name)
            if key != expected:
                log.warning(
                    "rejected out-of-scope vault reference for channel %s",
                    channel.id or index,
                    extra={"event": "secrets.invalid_channel_reference"},
                )
                continue
            secret = store.get(key)
            if not secret:
                log.warning(
                    "no stored notification secret for channel %s",
                    channel.id or index,
                    extra={"event": "secrets.missing_channel"},
                )
                continue
            setattr(channel, field_name, secret)
        headers = getattr(channel, "headers", None) or {}
        for header_name, header_value in list(headers.items()):
            if not isinstance(header_value, str) or not header_value.startswith(
                CHANNEL_VAULT_PREFIX
            ):
                continue
            key = header_value[len(CHANNEL_VAULT_PREFIX) :]
            expected = _channel_header_key(index, channel, header_name)
            if key != expected:
                log.warning(
                    "rejected out-of-scope vault reference for channel %s header",
                    channel.id or index,
                    extra={"event": "secrets.invalid_channel_reference"},
                )
                continue
            secret = store.get(key)
            if not secret:
                log.warning(
                    "no stored notification header secret for channel %s",
                    channel.id or index,
                    extra={"event": "secrets.missing_channel_header"},
                )
                continue
            headers[header_name] = secret
    for profile_name, index, channel in _profile_channels(config):
        channel_name = str(channel.get("id") or "")
        for field_name in CHANNEL_SECRET_FIELDS:
            value = channel.get(field_name, "")
            if not isinstance(value, str) or not value.startswith(CHANNEL_VAULT_PREFIX):
                continue
            key = value[len(CHANNEL_VAULT_PREFIX) :]
            expected = _profile_channel_key(profile_name, index, channel_name, field_name)
            if key != expected:
                log.warning(
                    "rejected out-of-scope vault reference in profile %s",
                    profile_name,
                    extra={"event": "secrets.invalid_channel_reference"},
                )
                continue
            secret = store.get(key)
            if secret:
                channel[field_name] = secret
        headers = channel.get("headers")
        if isinstance(headers, dict):
            for header_name, header_value in list(headers.items()):
                if not isinstance(header_value, str) or not header_value.startswith(
                    CHANNEL_VAULT_PREFIX
                ):
                    continue
                key = header_value[len(CHANNEL_VAULT_PREFIX) :]
                expected = _profile_channel_header_key(profile_name, index, channel_name, header_name)
                if key != expected:
                    log.warning(
                        "rejected out-of-scope vault reference in profile %s",
                        profile_name,
                        extra={"event": "secrets.invalid_channel_reference"},
                    )
                    continue
                secret = store.get(key)
                if secret:
                    headers[header_name] = secret
    return resolved


def unresolved_channel_secrets(config: VigilConfig) -> list:
    missing = []
    for index, channel in enumerate(config.notifications.channels):
        label = channel.id or ("channel-%d" % (index + 1))
        for field_name in CHANNEL_SECRET_FIELDS:
            value = getattr(channel, field_name, "")
            if isinstance(value, str) and value.startswith(CHANNEL_VAULT_PREFIX):
                missing.append("%s.%s" % (label, field_name))
        for header_name, header_value in (channel.headers or {}).items():
            if isinstance(header_value, str) and header_value.startswith(
                CHANNEL_VAULT_PREFIX
            ):
                missing.append("%s.header.%s" % (label, header_name))
    for profile_name, index, channel in _profile_channels(config):
        label = "profile.%s.%s" % (
            profile_name,
            channel.get("id") or ("channel-%d" % (index + 1)),
        )
        for field_name in CHANNEL_SECRET_FIELDS:
            value = channel.get(field_name, "")
            if isinstance(value, str) and value.startswith(CHANNEL_VAULT_PREFIX):
                missing.append("%s.%s" % (label, field_name))
        headers = channel.get("headers")
        if isinstance(headers, dict):
            for header_name, header_value in headers.items():
                if isinstance(header_value, str) and header_value.startswith(
                    CHANNEL_VAULT_PREFIX
                ):
                    missing.append("%s.header.%s" % (label, header_name))
    return missing


def clear_unresolved_channel_secrets(config: VigilConfig) -> list:
    missing = unresolved_channel_secrets(config)
    for channel in config.notifications.channels:
        for field_name in CHANNEL_SECRET_FIELDS:
            value = getattr(channel, field_name, "")
            if isinstance(value, str) and value.startswith(CHANNEL_VAULT_PREFIX):
                setattr(channel, field_name, "")
        headers = channel.headers or {}
        for header_name, header_value in list(headers.items()):
            if isinstance(header_value, str) and header_value.startswith(
                CHANNEL_VAULT_PREFIX
            ):
                headers[header_name] = ""
    for _profile_name, _index, channel in _profile_channels(config):
        for field_name in CHANNEL_SECRET_FIELDS:
            value = channel.get(field_name, "")
            if isinstance(value, str) and value.startswith(CHANNEL_VAULT_PREFIX):
                channel[field_name] = ""
        headers = channel.get("headers")
        if isinstance(headers, dict):
            for header_name, header_value in list(headers.items()):
                if isinstance(header_value, str) and header_value.startswith(
                    CHANNEL_VAULT_PREFIX
                ):
                    headers[header_name] = ""
    return missing


def protect_channel_secrets(
    config: VigilConfig, store: Optional[SecretStore], *, persist: bool = True
) -> int:
    protected = 0
    for index, channel in enumerate(config.notifications.channels):
        for field_name in CHANNEL_SECRET_FIELDS:
            value = getattr(channel, field_name, "")
            if not value or not isinstance(value, str):
                continue
            if value.startswith(CHANNEL_VAULT_PREFIX) or value == "***":
                continue
            key = _channel_key(index, channel, field_name)
            if persist and store is not None:
                store.set(key, value)
            setattr(channel, field_name, CHANNEL_VAULT_PREFIX + key)
            protected += 1
        headers = channel.headers or {}
        for header_name, header_value in list(headers.items()):
            if not isinstance(header_value, str) or not _sensitive_header(header_name):
                continue
            if not header_value or header_value.startswith(CHANNEL_VAULT_PREFIX):
                continue
            key = _channel_header_key(index, channel, header_name)
            if persist and store is not None:
                store.set(key, header_value)
            headers[header_name] = CHANNEL_VAULT_PREFIX + key
            protected += 1
    for profile_name, index, channel in _profile_channels(config):
        channel_name = str(channel.get("id") or "")
        for field_name in CHANNEL_SECRET_FIELDS:
            value = channel.get(field_name, "")
            if not value or not isinstance(value, str):
                continue
            if value.startswith(CHANNEL_VAULT_PREFIX) or value == "***":
                continue
            key = _profile_channel_key(profile_name, index, channel_name, field_name)
            if persist and store is not None:
                store.set(key, value)
            channel[field_name] = CHANNEL_VAULT_PREFIX + key
            protected += 1
        headers = channel.get("headers")
        if isinstance(headers, dict):
            for header_name, header_value in list(headers.items()):
                if not isinstance(header_value, str) or not _sensitive_header(header_name):
                    continue
                if not header_value or header_value.startswith(CHANNEL_VAULT_PREFIX):
                    continue
                key = _profile_channel_header_key(profile_name, index, channel_name, header_name)
                if persist and store is not None:
                    store.set(key, header_value)
                headers[header_name] = CHANNEL_VAULT_PREFIX + key
                protected += 1
    return protected


def protect_camera_sources(
    config: VigilConfig, store: Optional[SecretStore], *, persist: bool = True
) -> int:
    """Encrypt credential-bearing sources and replace them with ``vault``."""
    protected = 0
    for camera in config.cameras:
        source = camera.source
        if source == VAULT_SOURCE:
            continue
        if has_credentials(source):
            if persist and store is not None:
                store.set(camera.id, source)
            camera.source = VAULT_SOURCE
            protected += 1
        elif persist and store is not None and store.get(camera.id) is not None:
            # The operator replaced an encrypted source with a plain one, so
            # the old secret must not outlive it.
            store.delete(camera.id)
    return protected


def protected_config(
    config: VigilConfig,
    store: Optional[SecretStore],
    *,
    persist: bool = True,
) -> VigilConfig:
    """A deep copy safe to serialize, with every secret moved to the store.

    With ``persist=False`` the transformation is read-only and never mutates
    the vault; use it for display/diff/validation views.
    """
    copy = config.model_copy(deep=True)
    protect_camera_sources(copy, store, persist=persist)
    protect_channel_secrets(copy, store, persist=persist)
    return copy
