"""TOTP RFC 6238 vectors, replay protection and schema v7 migration."""

from __future__ import annotations

import sqlite3
import time
from pathlib import Path

import pytest

from vigil.storage.auth import (
    AuthStore,
    generate_totp_secret,
    match_totp_step,
    totp_code,
    verify_totp,
)
from vigil.storage.schema import SCHEMA_VERSION, create_schema, make_engine


def test_totp_rfc6238_vectors():
    secret = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"  # ASCII "12345678901234567890"
    assert totp_code(secret, 59, digits=8) == "94287082"
    assert totp_code(secret, 59, digits=6) == "287082"
    assert totp_code(secret, 1111111109, digits=8) == "07081804"
    assert totp_code(secret, 1111111111, digits=8) == "14050471"
    assert totp_code(secret, 1234567890, digits=8) == "89005924"
    assert totp_code(secret, 2000000000, digits=8) == "69279037"
    assert totp_code(secret, 20000000000, digits=8) == "65353130"


def test_totp_accepts_window_and_rejects_replay(tmp_path):
    engine = create_schema(make_engine(tmp_path / "auth.db"))
    now = [1_700_000_000.0]
    store = AuthStore(engine, clock=lambda: now[0])
    uid = store.create_user("alice", "password123", "admin")
    enrollment = store.start_totp_enrollment(uid)
    secret = enrollment["secret"]
    assert secret and secret == enrollment["secret"].upper().replace("=", "")
    assert "otpauth://totp/" in enrollment["otpauth_uri"]
    assert store.totp_status(uid) == {"enabled": False, "configured": True}

    # Invalid confirmation leaves TOTP disabled.
    with pytest.raises(ValueError):
        store.confirm_totp_enrollment(uid, "000000")
    assert store.totp_status(uid)["enabled"] is False

    code = totp_code(secret, now[0])
    recovery = store.confirm_totp_enrollment(uid, code)
    assert len(recovery) == 8
    assert store.totp_status(uid)["enabled"] is True
    # The plaintext secret must never appear in the SQLite file.
    db_bytes = (tmp_path / "auth.db").read_bytes()
    assert secret.encode() not in db_bytes
    assert b"otpauth" not in db_bytes

    # Password alone fails; the same code is accepted once and replay denied.
    assert store.verify("alice", "password123") is None
    first = store.verify("alice", "password123", code, now=now[0])
    assert first is not None and first["id"] == uid
    replay = store.verify("alice", "password123", code, now=now[0])
    assert replay is None

    # Previous/next step within +/-1 window works once each (previous step
    # is below last_step and must not work; next step can).
    previous = totp_code(secret, now[0] - 30)
    assert store.verify("alice", "password123", previous, now=now[0]) is None
    next_code = totp_code(secret, now[0] + 30)
    assert store.verify("alice", "password123", next_code, now=now[0]) is not None
    assert store.verify("alice", "password123", next_code, now=now[0]) is None

    # Recovery codes are single use.
    assert store.verify_recovery_code(uid, recovery[0]) is True
    assert store.verify_recovery_code(uid, recovery[0]) is False
    assert store.verify("alice", "password123", recovery[1]) is not None

    # Rotating/regenerating invalidates old recovery codes.
    now[0] += 30
    rotated = store.regenerate_recovery_codes(uid)
    assert store.verify("alice", "password123", recovery[2]) is None
    assert store.verify_recovery_code(uid, rotated[0]) is True

    store.disable_totp(uid)
    assert store.totp_status(uid) == {"enabled": False, "configured": False}
    assert store.verify("alice", "password123") is not None


def test_window_matcher_returns_step_and_rejects_wrong():
    secret = generate_totp_secret()
    now = 1_700_000_000.0
    assert verify_totp(secret, "000000", now) in (None, match_totp_step(secret, "000000", now))
    code = totp_code(secret, now)
    step = verify_totp(secret, code, now)
    assert isinstance(step, int)
    assert verify_totp(secret, "abc", now) is None
    assert match_totp_step(secret, code, now + 90) is None


def test_schema_v7_migrates_v6_database_with_private_backup(tmp_path):
    path = tmp_path / "old.db"
    connection = sqlite3.connect(str(path))
    connection.executescript(
        """
        CREATE TABLE schema_meta (key VARCHAR(64) PRIMARY KEY, value VARCHAR(255) NOT NULL);
        INSERT INTO schema_meta VALUES ('schema_version', '6');
        CREATE TABLE user (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username VARCHAR(64) NOT NULL UNIQUE,
            password_hash TEXT NOT NULL,
            role VARCHAR(16) NOT NULL DEFAULT 'viewer',
            enabled INTEGER NOT NULL DEFAULT 1,
            created_at FLOAT NOT NULL,
            updated_at FLOAT NOT NULL,
            last_login_at FLOAT
        );
        INSERT INTO user (username, password_hash, role, enabled, created_at, updated_at)
        VALUES ('olduser', 'scrypt$16384$8$1$00$00', 'admin', 1, 1.0, 1.0);
        """
    )
    connection.commit()
    connection.close()
    engine = create_schema(make_engine(path))
    with engine.connect() as conn:
        columns = {
            row[1] for row in conn.exec_driver_sql("PRAGMA table_info(user)").fetchall()
        }
        version = conn.exec_driver_sql(
            "SELECT value FROM schema_meta WHERE key='schema_version'"
        ).scalar()
    assert SCHEMA_VERSION == "7"
    assert version == "7"
    assert {"totp_secret_enc", "totp_enabled", "totp_last_step"} <= columns
    assert list(tmp_path.glob("old.db.pre-migrate-v6-*.bak"))
    store = AuthStore(engine)
    assert store.get_user(1)["username"] == "olduser"
    assert store.totp_status(1) == {"enabled": False, "configured": False}
