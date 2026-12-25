"""Local user accounts, sessions and API keys. No plaintext secrets stored."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import secrets
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional
from urllib.parse import quote

from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import delete, insert, select, update
from sqlalchemy.engine import Engine

from ..permissions import private_file
from .schema import (
    api_key,
    session as session_table,
    user as user_table,
    user_recovery_code,
)

USERNAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{2,31}$")
ROLES = ("admin", "operator", "viewer")

VIEWER_PERMISSIONS = frozenset(
    {
        "live.view",
        "events.view",
        "recordings.view",
        "people.view",
        "cameras.view",
    }
)
OPERATOR_PERMISSIONS = VIEWER_PERMISSIONS | frozenset(
    {
        "events.export",
        "recordings.export",
        "people.edit",
        "clusters.edit",
        "notifications.view",
        "diagnostics.view",
        "settings.view",
    }
)
ADMIN_PERMISSIONS = OPERATOR_PERMISSIONS | frozenset(
    {
        "events.delete",
        "recordings.delete",
        "people.delete",
        "cameras.edit",
        "settings.edit",
        "users.manage",
        "api.manage",
        "audit.view",
        "system.manage",
        "backup.manage",
        "onvif.discover",
        "ptz.control",
    }
)
ROLE_PERMISSIONS = {
    "viewer": VIEWER_PERMISSIONS,
    "operator": OPERATOR_PERMISSIONS,
    "admin": ADMIN_PERMISSIONS,
}

SCRYPT_N = 2**14
SCRYPT_R = 8
SCRYPT_P = 1
SCRYPT_DKLEN = 32


def has_permission(role: str, permission: str) -> bool:
    return permission in ROLE_PERMISSIONS.get(str(role or ""), frozenset())


def hash_password(password: str) -> str:
    value = str(password or "")
    if len(value) < 8:
        raise ValueError("password must be at least 8 characters")
    if len(value) > 1024:
        raise ValueError("password is too long")
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(
        value.encode("utf-8"),
        salt=salt,
        n=SCRYPT_N,
        r=SCRYPT_R,
        p=SCRYPT_P,
        dklen=SCRYPT_DKLEN,
    )
    return "scrypt$%d$%d$%d$%s$%s" % (
        SCRYPT_N,
        SCRYPT_R,
        SCRYPT_P,
        salt.hex(),
        digest.hex(),
    )


def verify_password(password: str, encoded: str) -> bool:
    try:
        if len(str(password or "").encode("utf-8")) > 1024:
            return False
        scheme, n, r, p, salt_hex, digest_hex = str(encoded).split("$")
        if scheme != "scrypt":
            return False
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(digest_hex)
        actual = hashlib.scrypt(
            str(password or "").encode("utf-8"),
            salt=salt,
            n=int(n),
            r=int(r),
            p=int(p),
            dklen=len(expected),
        )
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(actual, expected)


def _token_hash(token: str) -> str:
    return hashlib.sha256(str(token).encode("utf-8")).hexdigest()


TOTP_PERIOD_S = 30
TOTP_DIGITS = 6
TOTP_ISSUER = "Vigil"
_TOTP_FERNET_LOCK = threading.Lock()
_TOTP_FERNET_CACHE: Dict[str, Fernet] = {}


def generate_totp_secret() -> str:
    """Generate a 160-bit base32 TOTP secret compatible with authenticator apps."""
    return base64.b32encode(secrets.token_bytes(20)).decode("ascii").rstrip("=")


def _totp_key(secret: str) -> bytes:
    text = str(secret or "").strip().upper().replace(" ", "")
    padding = (-len(text)) % 8
    try:
        return base64.b32decode(text + "=" * padding)
    except Exception as err:
        raise ValueError("invalid TOTP secret") from err


def totp_code(
    secret: str,
    timestamp: Optional[float] = None,
    *,
    period: int = TOTP_PERIOD_S,
    digits: int = TOTP_DIGITS,
    algorithm: str = "sha1",
) -> str:
    """RFC 6238 TOTP code (SHA1/30 s/6 digits by default)."""
    stamp = time.time() if timestamp is None else float(timestamp)
    counter = int(stamp // max(1, int(period)))
    msg = counter.to_bytes(8, "big")
    digest_fn = {
        "sha1": hashlib.sha1,
        "sha256": hashlib.sha256,
        "sha512": hashlib.sha512,
    }.get(str(algorithm or "sha1").lower(), hashlib.sha1)
    digest = hmac.new(_totp_key(secret), msg, digest_fn).digest()
    offset = digest[-1] & 0x0F
    number = (
        int.from_bytes(digest[offset : offset + 4], "big") & 0x7FFFFFFF
    ) % (10 ** int(digits))
    return str(number).zfill(int(digits))


def match_totp_step(
    secret: str,
    code: str,
    timestamp: Optional[float] = None,
    *,
    window: int = 1,
    period: int = TOTP_PERIOD_S,
    digits: int = TOTP_DIGITS,
) -> Optional[int]:
    """Return the matching time step within +/- window, or None."""
    supplied = "".join(str(code or "").split())
    if len(supplied) != int(digits) or not supplied.isdigit():
        return None
    stamp = time.time() if timestamp is None else float(timestamp)
    current = int(stamp // max(1, int(period)))
    for step in range(current - int(window), current + int(window) + 1):
        expected = totp_code(
            secret,
            step * period,
            period=period,
            digits=digits,
        )
        if hmac.compare_digest(expected, supplied):
            return step
    return None


def verify_totp(
    secret: str,
    code: str,
    timestamp: Optional[float] = None,
    *,
    window: int = 1,
) -> Optional[int]:
    return match_totp_step(secret, code, timestamp, window=window)


def _totp_fernet_key_path(engine: Engine) -> Optional[Path]:
    database = getattr(getattr(engine, "url", None), "database", None)
    if not database or database == ":memory:":
        return None
    return Path(database).parent / "totp.key"


def _totp_fernet(engine: Engine) -> Fernet:
    cache_key = str(getattr(getattr(engine, "url", None), "database", "") or ":memory:")
    with _TOTP_FERNET_LOCK:
        cached = _TOTP_FERNET_CACHE.get(cache_key)
        if cached is not None:
            return cached
        path = _totp_fernet_key_path(engine)
        if path is None:
            key = Fernet.generate_key()
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            if path.is_file():
                key = path.read_bytes().strip()
            else:
                key = Fernet.generate_key()
                try:
                    with path.open("xb") as handle:
                        handle.write(key)
                    private_file(path, 0o600)
                except FileExistsError:
                    key = path.read_bytes().strip()
        fernet = Fernet(key)
        _TOTP_FERNET_CACHE[cache_key] = fernet
        return fernet


class AuthStore:
    def __init__(
        self,
        engine: Engine,
        clock: Callable[[], float] = time.time,
        *,
        secret_store=None,
    ) -> None:
        self.engine = engine
        self._clock = clock
        self._secret_store = secret_store
        self._touch_lock = threading.Lock()
        self._last_session_touch: Dict[str, float] = {}
        self._last_key_touch: Dict[int, float] = {}
        self._session_creates = 0

    def _now(self) -> float:
        return float(self._clock())

    def needs_setup(self) -> bool:
        with self.engine.connect() as conn:
            value = conn.execute(
                select(user_table.c.id).limit(1)
            ).first()
        return value is None

    def _validate_role(self, role: str) -> str:
        value = str(role or "").strip().lower()
        if value not in ROLES:
            raise ValueError("role must be admin, operator or viewer")
        return value

    @staticmethod
    def _validate_username(username: str) -> str:
        value = str(username or "").strip()
        if not USERNAME_RE.match(value):
            raise ValueError(
                "username must be 3-32 characters of letters, digits, . _ -"
            )
        return value

    def create_user(self, username: str, password: str, role: str = "admin") -> int:
        name = self._validate_username(username)
        role_value = self._validate_role(role)
        encoded = hash_password(password)
        now = self._now()
        with self.engine.begin() as conn:
            exists = conn.execute(
                select(user_table.c.id).where(user_table.c.username == name)
            ).first()
            if exists is not None:
                raise ValueError("username already exists")
            result = conn.execute(
                user_table.insert().values(
                    username=name,
                    password_hash=encoded,
                    role=role_value,
                    enabled=1,
                    created_at=now,
                    updated_at=now,
                )
            )
            return int(result.inserted_primary_key[0])

    def _totp_secret_value(self, row) -> Optional[str]:
        encoded = str(getattr(row, "totp_secret_enc", "") or "")
        if not encoded:
            return None
        if encoded.startswith("vault:"):
            if self._secret_store is None:
                return None
            return self._secret_store.get(encoded[len("vault:") :])
        if encoded.startswith("fernet:"):
            try:
                return _totp_fernet(self.engine).decrypt(
                    encoded[len("fernet:") :].encode("ascii")
                ).decode("utf-8")
            except (InvalidToken, ValueError, UnicodeDecodeError):
                return None
        return None

    def _store_totp_secret(self, user_id: int, secret: str) -> str:
        if self._secret_store is not None:
            key = "user:totp:%d" % int(user_id)
            self._secret_store.set(key, secret)
            return "vault:" + key
        token = _totp_fernet(self.engine).encrypt(secret.encode("utf-8"))
        return "fernet:" + token.decode("ascii")

    def _consume_totp_or_recovery(
        self, user_id: int, code: str, now: Optional[float] = None
    ) -> bool:
        supplied = str(code or "").strip()
        if not supplied:
            return False
        with self.engine.connect() as conn:
            row = conn.execute(
                select(user_table).where(user_table.c.id == int(user_id))
            ).first()
        if row is None or not bool(getattr(row, "totp_enabled", 0)):
            return False
        secret = self._totp_secret_value(row)
        stamp = self._now() if now is None else float(now)
        if secret:
            step = match_totp_step(secret, supplied, stamp, window=1)
            if step is not None:
                with self.engine.begin() as conn:
                    current = conn.execute(
                        select(user_table.c.totp_last_step).where(
                            user_table.c.id == int(user_id)
                        )
                    ).scalar()
                    if current is not None and step <= int(current):
                        return False
                    conn.execute(
                        update(user_table)
                        .where(user_table.c.id == int(user_id))
                        .values(totp_last_step=step, updated_at=stamp)
                    )
                return True
        normalized = re.sub(r"[^A-Z0-9]", "", supplied.upper())
        if not normalized:
            return False
        digest = hashlib.sha256(normalized.encode("utf-8")).hexdigest()
        with self.engine.begin() as conn:
            found = conn.execute(
                select(user_recovery_code.c.id).where(
                    user_recovery_code.c.user_id == int(user_id),
                    user_recovery_code.c.code_hash == digest,
                    user_recovery_code.c.used_at.is_(None),
                )
            ).first()
            if found is None:
                return False
            conn.execute(
                update(user_recovery_code)
                .where(user_recovery_code.c.id == int(found.id))
                .values(used_at=stamp)
            )
        return True

    def totp_status(self, user_id: int) -> Dict[str, Any]:
        with self.engine.connect() as conn:
            row = conn.execute(
                select(
                    user_table.c.totp_secret_enc,
                    user_table.c.totp_enabled,
                ).where(user_table.c.id == int(user_id))
            ).first()
        if row is None:
            return {"enabled": False, "configured": False}
        return {
            "enabled": bool(row.totp_enabled),
            "configured": bool(row.totp_secret_enc),
        }

    def totp_required(self, username: str) -> bool:
        with self.engine.connect() as conn:
            row = conn.execute(
                select(user_table.c.totp_enabled).where(
                    user_table.c.username == str(username or "").strip()
                )
            ).first()
        return bool(row is not None and row[0])

    def start_totp_enrollment(self, user_id: int) -> Dict[str, Any]:
        with self.engine.connect() as conn:
            row = conn.execute(
                select(user_table).where(user_table.c.id == int(user_id))
            ).first()
        if row is None:
            raise ValueError("user does not exist")
        secret = generate_totp_secret()
        encoded = self._store_totp_secret(int(user_id), secret)
        with self.engine.begin() as conn:
            conn.execute(
                update(user_table)
                .where(user_table.c.id == int(user_id))
                .values(
                    totp_secret_enc=encoded,
                    totp_enabled=0,
                    totp_last_step=None,
                    updated_at=self._now(),
                )
            )
        label = quote("%s:%s" % (TOTP_ISSUER, row.username), safe=":")
        uri = (
            "otpauth://totp/%s?secret=%s&issuer=%s&algorithm=SHA1&digits=%d&period=%d"
            % (label, secret, TOTP_ISSUER, TOTP_DIGITS, TOTP_PERIOD_S)
        )
        return {
            "user_id": int(user_id),
            "username": row.username,
            "secret": secret,
            "otpauth_uri": uri,
            "issuer": TOTP_ISSUER,
            "digits": TOTP_DIGITS,
            "period": TOTP_PERIOD_S,
        }

    def setup_totp(self, user_id: int) -> Dict[str, Any]:
        return self.start_totp_enrollment(user_id)

    def begin_totp(self, user_id: int) -> Dict[str, Any]:
        return self.start_totp_enrollment(user_id)

    def _new_recovery_codes(self, user_id: int, now: float) -> List[str]:
        codes = []
        hashes = []
        for _ in range(8):
            raw = secrets.token_hex(4).upper()
            code = raw[:4] + "-" + raw[4:]
            codes.append(code)
            hashes.append(
                {
                    "user_id": int(user_id),
                    "code_hash": hashlib.sha256(raw.encode("utf-8")).hexdigest(),
                    "used_at": None,
                    "created_at": now,
                }
            )
        with self.engine.begin() as conn:
            conn.execute(
                delete(user_recovery_code).where(
                    user_recovery_code.c.user_id == int(user_id)
                )
            )
            conn.execute(insert(user_recovery_code), hashes)
        return codes

    def confirm_totp_enrollment(
        self, user_id: int, code: str, now: Optional[float] = None
    ) -> List[str]:
        stamp = self._now() if now is None else float(now)
        with self.engine.connect() as conn:
            row = conn.execute(
                select(user_table).where(user_table.c.id == int(user_id))
            ).first()
        if row is None:
            raise ValueError("user does not exist")
        secret = self._totp_secret_value(row)
        if not secret:
            raise ValueError("no TOTP enrollment is pending")
        step = match_totp_step(secret, code, stamp, window=1)
        if step is None:
            raise ValueError("invalid TOTP code")
        with self.engine.begin() as conn:
            conn.execute(
                update(user_table)
                .where(user_table.c.id == int(user_id))
                .values(
                    totp_enabled=1,
                    totp_last_step=None,
                    updated_at=stamp,
                )
            )
        return self._new_recovery_codes(int(user_id), stamp)

    def verify_totp(self, user_id: int, code: str, now: Optional[float] = None) -> bool:
        return self._consume_totp_or_recovery(user_id, code, now)

    def verify_user_totp(self, user_id: int, code: str, now: Optional[float] = None) -> bool:
        return self._consume_totp_or_recovery(user_id, code, now)

    def verify_recovery_code(
        self, user_id: int, code: str, now: Optional[float] = None
    ) -> bool:
        supplied = str(code or "").strip()
        normalized = re.sub(r"[^A-Z0-9]", "", supplied.upper())
        if not normalized:
            return False
        digest = hashlib.sha256(normalized.encode("utf-8")).hexdigest()
        stamp = self._now() if now is None else float(now)
        with self.engine.begin() as conn:
            found = conn.execute(
                select(user_recovery_code.c.id).where(
                    user_recovery_code.c.user_id == int(user_id),
                    user_recovery_code.c.code_hash == digest,
                    user_recovery_code.c.used_at.is_(None),
                )
            ).first()
            if found is None:
                return False
            conn.execute(
                update(user_recovery_code)
                .where(user_recovery_code.c.id == int(found.id))
                .values(used_at=stamp)
            )
        return True

    def regenerate_recovery_codes(self, user_id: int) -> List[str]:
        status = self.totp_status(user_id)
        if not status.get("enabled"):
            raise ValueError("TOTP is not enabled for this user")
        return self._new_recovery_codes(int(user_id), self._now())

    def disable_totp(self, user_id: int) -> None:
        with self.engine.connect() as conn:
            row = conn.execute(
                select(user_table.c.totp_secret_enc).where(
                    user_table.c.id == int(user_id)
                )
            ).first()
        if row is not None and str(row[0] or "").startswith("vault:") and self._secret_store is not None:
            try:
                self._secret_store.delete(str(row[0])[len("vault:") :])
            except Exception:
                pass
        with self.engine.begin() as conn:
            conn.execute(
                update(user_table)
                .where(user_table.c.id == int(user_id))
                .values(
                    totp_secret_enc=None,
                    totp_enabled=0,
                    totp_last_step=None,
                    updated_at=self._now(),
                )
            )
            conn.execute(
                delete(user_recovery_code).where(
                    user_recovery_code.c.user_id == int(user_id)
                )
            )

    def check_password(self, username: str, password: str) -> Optional[Dict[str, Any]]:
        """Validate the password factor without consuming a TOTP code."""
        name = str(username or "").strip()
        if len(str(password or "").encode("utf-8")) > 1024:
            return None
        with self.engine.connect() as conn:
            row = conn.execute(
                select(user_table).where(user_table.c.username == name)
            ).first()
        if row is None or not bool(row.enabled):
            try:
                hashlib.scrypt(
                    str(password or "").encode("utf-8"),
                    salt=b"\x00" * 16,
                    n=SCRYPT_N,
                    r=SCRYPT_R,
                    p=SCRYPT_P,
                    dklen=SCRYPT_DKLEN,
                )
            except Exception:
                pass
            return None
        if not verify_password(password, row.password_hash):
            return None
        return {
            "id": int(row.id),
            "username": row.username,
            "role": row.role,
            "enabled": bool(row.enabled),
            "totp_enabled": bool(getattr(row, "totp_enabled", 0)),
        }

    def verify(
        self,
        username: str,
        password: str,
        totp_code: Optional[str] = None,
        *,
        now: Optional[float] = None,
    ) -> Optional[Dict[str, Any]]:
        first = self.check_password(username, password)
        if first is None:
            return None
        if first.get("totp_enabled"):
            if not totp_code:
                return None
            if not self._consume_totp_or_recovery(first["id"], str(totp_code), now):
                return None
        stamp = self._now() if now is None else float(now)
        with self.engine.begin() as conn:
            conn.execute(
                update(user_table)
                .where(user_table.c.id == int(first["id"]))
                .values(last_login_at=stamp)
            )
        return {
            "id": int(first["id"]),
            "username": first["username"],
            "role": first["role"],
            "enabled": bool(first["enabled"]),
        }

    def set_password(self, user_id: int, password: str) -> None:
        encoded = hash_password(password)
        now = self._now()
        with self.engine.begin() as conn:
            conn.execute(
                update(user_table)
                .where(user_table.c.id == int(user_id))
                .values(password_hash=encoded, updated_at=now)
            )
            conn.execute(
                delete(session_table).where(
                    session_table.c.user_id == int(user_id)
                )
            )

    def enabled_admin_count(self, conn=None) -> int:
        stmt = (
            select(user_table.c.id)
            .where(user_table.c.role == "admin", user_table.c.enabled == 1)
        )
        if conn is not None:
            return len(conn.execute(stmt).all())
        with self.engine.connect() as local:
            return len(local.execute(stmt).all())

    def _guard_last_admin(self, conn, user_id: int, *, removing: bool) -> None:
        row = conn.execute(
            select(user_table.c.role, user_table.c.enabled).where(
                user_table.c.id == int(user_id)
            )
        ).first()
        if row is None:
            return
        is_enabled_admin = row.role == "admin" and bool(row.enabled)
        if removing and is_enabled_admin and self.enabled_admin_count(conn) <= 1:
            raise ValueError("cannot remove the last enabled administrator")

    def set_role(self, user_id: int, role: str) -> None:
        role_value = self._validate_role(role)
        with self.engine.begin() as conn:
            if role_value != "admin":
                self._guard_last_admin(conn, int(user_id), removing=True)
            conn.execute(
                update(user_table)
                .where(user_table.c.id == int(user_id))
                .values(role=role_value, updated_at=self._now())
            )

    def set_enabled(self, user_id: int, enabled: bool) -> None:
        with self.engine.begin() as conn:
            if not enabled:
                self._guard_last_admin(conn, int(user_id), removing=True)
            conn.execute(
                update(user_table)
                .where(user_table.c.id == int(user_id))
                .values(enabled=1 if enabled else 0, updated_at=self._now())
            )
            if not enabled:
                conn.execute(
                    delete(session_table).where(
                        session_table.c.user_id == int(user_id)
                    )
                )

    def delete_user(self, user_id: int) -> None:
        with self.engine.begin() as conn:
            self._guard_last_admin(conn, int(user_id), removing=True)
            conn.execute(
                delete(user_table).where(user_table.c.id == int(user_id))
            )

    def list_users(self) -> List[Dict[str, Any]]:
        with self.engine.connect() as conn:
            rows = conn.execute(
                select(user_table).order_by(user_table.c.username)
            )
            return [
                {
                    "id": int(row.id),
                    "username": row.username,
                    "role": row.role,
                    "enabled": bool(row.enabled),
                    "created_at": row.created_at,
                    "updated_at": row.updated_at,
                    "last_login_at": row.last_login_at,
                    "totp_enabled": bool(getattr(row, "totp_enabled", 0)),
                }
                for row in rows
            ]

    def get_user(self, user_id: int) -> Optional[Dict[str, Any]]:
        for row in self.list_users():
            if row["id"] == int(user_id):
                return row
        return None

    def create_session(
        self,
        user_id: int,
        ttl_s: float = 12 * 3600,
        *,
        ip: Optional[str] = None,
        user_agent: Optional[str] = None,
    ) -> Dict[str, Any]:
        token = secrets.token_urlsafe(32)
        csrf = secrets.token_urlsafe(24)
        now = self._now()
        expires = now + max(1.0, float(ttl_s))
        with self.engine.begin() as conn:
            exists = conn.execute(
                select(user_table.c.id).where(user_table.c.id == int(user_id))
            ).first()
            if exists is None:
                raise ValueError("user does not exist")
            conn.execute(
                session_table.insert().values(
                    token_hash=_token_hash(token),
                    user_id=int(user_id),
                    csrf_token=csrf,
                    created_at=now,
                    expires_at=expires,
                    last_seen_at=now,
                    ip=(str(ip)[:64] if ip else None),
                    user_agent=(str(user_agent)[:512] if user_agent else None),
                )
            )
            self._session_creates += 1
            if self._session_creates % 100 == 0:
                conn.execute(
                    delete(session_table).where(
                        session_table.c.expires_at <= now
                    )
                )
        return {
            "token": token,
            "csrf_token": csrf,
            "expires_at": expires,
            "user_id": int(user_id),
        }

    def session(self, token: str) -> Optional[Dict[str, Any]]:
        if not token:
            return None
        key = _token_hash(token)
        now = self._now()
        with self.engine.connect() as conn:
            row = conn.execute(
                select(
                    session_table.c.user_id,
                    session_table.c.csrf_token,
                    session_table.c.created_at,
                    session_table.c.expires_at,
                    session_table.c.last_seen_at,
                    user_table.c.username,
                    user_table.c.role,
                    user_table.c.enabled,
                )
                .join(user_table, user_table.c.id == session_table.c.user_id)
                .where(session_table.c.token_hash == key)
            ).first()
        if row is None:
            return None
        if row.expires_at <= now or not bool(row.enabled):
            with self.engine.begin() as conn:
                conn.execute(
                    delete(session_table).where(
                        session_table.c.token_hash == key
                    )
                )
            return None
        # Throttle last_seen writes so read-heavy polling does not turn every
        # request into a SQLite write transaction.
        with self._touch_lock:
            previous = self._last_session_touch.get(key)
            touch = previous is None or now - previous >= 60.0
            if touch:
                self._last_session_touch[key] = now
        if touch:
            with self.engine.begin() as conn:
                conn.execute(
                    update(session_table)
                    .where(session_table.c.token_hash == key)
                    .values(last_seen_at=now)
                )
        return {
            "user_id": int(row.user_id),
            "username": row.username,
            "role": row.role,
            "csrf_token": row.csrf_token,
            "created_at": row.created_at,
            "expires_at": row.expires_at,
            "last_seen_at": row.last_seen_at,
        }

    def delete_session(self, token: str) -> None:
        if not token:
            return
        with self.engine.begin() as conn:
            conn.execute(
                delete(session_table).where(
                    session_table.c.token_hash == _token_hash(token)
                )
            )

    def delete_sessions_for_user(self, user_id: int) -> None:
        with self.engine.begin() as conn:
            conn.execute(
                delete(session_table).where(
                    session_table.c.user_id == int(user_id)
                )
            )

    def purge_expired_sessions(self) -> int:
        with self.engine.begin() as conn:
            result = conn.execute(
                delete(session_table).where(
                    session_table.c.expires_at <= self._now()
                )
            )
            return int(result.rowcount or 0)

    def create_api_key(
        self,
        name: str,
        role: str = "viewer",
        *,
        scopes: Optional[Iterable[str]] = None,
        expires_at: Optional[float] = None,
    ) -> Dict[str, Any]:
        role_value = self._validate_role(role)
        label = str(name or "").strip()
        if not label or len(label) > 128:
            raise ValueError("api key name is required")
        scope_list = sorted({str(scope).strip() for scope in (scopes or []) if str(scope).strip()})
        token = "vg_" + secrets.token_urlsafe(32)
        prefix = token[:12]
        now = self._now()
        with self.engine.begin() as conn:
            result = conn.execute(
                api_key.insert().values(
                    name=label,
                    key_hash=_token_hash(token),
                    prefix=prefix,
                    role=role_value,
                    scopes=json.dumps(scope_list) if scope_list else None,
                    created_at=now,
                    expires_at=(float(expires_at) if expires_at is not None else None),
                )
            )
            key_id = int(result.inserted_primary_key[0])
        return {
            "id": key_id,
            "name": label,
            "token": token,
            "prefix": prefix,
            "role": role_value,
            "scopes": scope_list,
            "created_at": now,
            "expires_at": expires_at,
        }

    def api_key(self, token: str) -> Optional[Dict[str, Any]]:
        if not token:
            return None
        now = self._now()
        with self.engine.connect() as conn:
            row = conn.execute(
                select(api_key).where(api_key.c.key_hash == _token_hash(token))
            ).first()
        if row is None or row.revoked_at is not None:
            return None
        if row.expires_at is not None and float(row.expires_at) <= now:
            return None
        with self._touch_lock:
            previous = self._last_key_touch.get(int(row.id))
            touch = previous is None or now - previous >= 60.0
            if touch:
                self._last_key_touch[int(row.id)] = now
        if touch:
            with self.engine.begin() as conn:
                conn.execute(
                    update(api_key)
                    .where(api_key.c.id == row.id)
                    .values(last_used_at=now)
                )
        scopes = []
        if row.scopes:
            try:
                scopes = list(json.loads(row.scopes))
            except (ValueError, TypeError):
                scopes = []
        return {
            "id": int(row.id),
            "name": row.name,
            "prefix": row.prefix,
            "role": row.role,
            "scopes": scopes,
            "created_at": row.created_at,
            "expires_at": row.expires_at,
        }

    def has_api_permission(self, token: str, permission: str) -> bool:
        key = self.api_key(token)
        if key is None:
            return False
        if not has_permission(key["role"], permission):
            return False
        scopes = key.get("scopes") or []
        if not scopes or "*" in scopes:
            return True
        return permission in scopes

    def revoke_api_key(self, key_id: int) -> None:
        with self.engine.begin() as conn:
            conn.execute(
                update(api_key)
                .where(api_key.c.id == int(key_id))
                .values(revoked_at=self._now())
            )

    def list_api_keys(self) -> List[Dict[str, Any]]:
        with self.engine.connect() as conn:
            rows = conn.execute(
                select(api_key).order_by(api_key.c.created_at.desc())
            )
            result = []
            for row in rows:
                scopes = []
                if row.scopes:
                    try:
                        scopes = list(json.loads(row.scopes))
                    except (ValueError, TypeError):
                        scopes = []
                result.append(
                    {
                        "id": int(row.id),
                        "name": row.name,
                        "prefix": row.prefix,
                        "role": row.role,
                        "scopes": scopes,
                        "created_at": row.created_at,
                        "expires_at": row.expires_at,
                        "last_used_at": row.last_used_at,
                        "revoked_at": row.revoked_at,
                    }
                )
            return result
