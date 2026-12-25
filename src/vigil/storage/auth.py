"""Local user accounts, sessions and API keys. No plaintext secrets stored."""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
import threading
import time
from typing import Any, Callable, Dict, Iterable, List, Optional

from sqlalchemy import delete, select, update
from sqlalchemy.engine import Engine

from .schema import api_key, session as session_table, user as user_table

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


class AuthStore:
    def __init__(self, engine: Engine, clock: Callable[[], float] = time.time) -> None:
        self.engine = engine
        self._clock = clock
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

    def verify(self, username: str, password: str) -> Optional[Dict[str, Any]]:
        name = str(username or "").strip()
        if len(str(password or "").encode("utf-8")) > 1024:
            return None
        with self.engine.connect() as conn:
            row = conn.execute(
                select(user_table).where(user_table.c.username == name)
            ).first()
        if row is None or not bool(row.enabled):
            # Spend comparable scrypt work for unknown/disabled users so
            # username probing cannot rely on response timing.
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
        now = self._now()
        with self.engine.begin() as conn:
            conn.execute(
                update(user_table)
                .where(user_table.c.id == row.id)
                .values(last_login_at=now)
            )
        return {
            "id": int(row.id),
            "username": row.username,
            "role": row.role,
            "enabled": bool(row.enabled),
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
