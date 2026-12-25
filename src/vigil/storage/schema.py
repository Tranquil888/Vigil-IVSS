"""SQLite schema. SQLAlchemy Core, no ORM, WAL, foreign keys on."""

from __future__ import annotations

import os
import sqlite3
import time
from pathlib import Path
from typing import Union

from sqlalchemy import (
    Column,
    Float,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    MetaData,
    String,
    Table,
    Text,
    create_engine,
    event as sa_event,
)
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.engine import Engine

from ..permissions import private_dir, private_file

SCHEMA_VERSION = "7"

EXPECTED_TABLES = frozenset(
    {
        "schema_meta",
        "camera",
        "role",
        "person",
        "person_image",
        "embedding",
        "tracklet",
        "event",
        "snapshot",
        "unknown_cluster",
        "notification",
        "recording_segment",
        "user",
        "session",
        "api_key",
        "user_recovery_code",
        "audit_log",
    }
)

metadata = MetaData()

schema_meta = Table(
    "schema_meta",
    metadata,
    Column("key", String(64), primary_key=True),
    Column("value", String(255), nullable=False),
)

camera = Table(
    "camera",
    metadata,
    Column("id", String(64), primary_key=True),
    Column("name", String(128), nullable=False),
    Column("created_at", Float, nullable=False),
)

role = Table(
    "role",
    metadata,
    Column("slug", String(32), primary_key=True),
    Column("label", String(64), nullable=False),
    Column("alert", Integer, nullable=False, default=0),
    Column("created_at", Float, nullable=False),
)

person = Table(
    "person",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("name", String(128), nullable=False),
    Column("notes", Text, nullable=True),
    Column("enabled", Integer, nullable=False, default=1),
    Column("alias", Text, nullable=True),
    Column("role", String(32), nullable=False, default="resident"),
    Column("notify_enabled", Integer, nullable=False, default=1),
    Column("watchlist", Integer, nullable=False, default=0),
    Column("threshold_override", Float, nullable=True),
    Column("avatar_path", Text, nullable=True),
    Column("created_at", Float, nullable=False),
    Column("updated_at", Float, nullable=False),
)

person_image = Table(
    "person_image",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("person_id", Integer, ForeignKey("person.id", ondelete="CASCADE"), nullable=False),
    Column("path", Text, nullable=False),
    Column("sha256", String(64), nullable=False),
    Column("quality", Float, nullable=False, default=0.0),
    Column("added_at", Float, nullable=False),
    Index("ix_person_image_person", "person_id"),
    Index("ix_person_image_sha", "sha256"),
)

embedding = Table(
    "embedding",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("person_id", Integer, ForeignKey("person.id", ondelete="CASCADE"), nullable=False),
    Column(
        "person_image_id",
        Integer,
        ForeignKey("person_image.id", ondelete="CASCADE"),
        nullable=True,
    ),
    Column("model_id", String(64), nullable=False),
    Column("model_version", String(64), nullable=False, default="1"),
    Column("dim", Integer, nullable=False),
    Column("vector", LargeBinary, nullable=False),
    Index("ix_embedding_person_model", "person_id", "model_id"),
    Index("ix_embedding_model_person", "model_id", "person_id"),
)

tracklet = Table(
    "tracklet",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("camera_id", String(64), nullable=False),
    Column("started_at", Float, nullable=False),
    Column("ended_at", Float, nullable=True),
    Column("decision", String(32), nullable=False),
    Column("person_id", Integer, ForeignKey("person.id", ondelete="SET NULL"), nullable=True),
    Column("agg_score", Float, nullable=True),
    Column("n_obs", Integer, nullable=False, default=0),
    Index("ix_tracklet_camera_ts", "camera_id", "started_at"),
)

snapshot = Table(
    "snapshot",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("path", Text, nullable=False),
    Column("sha256", String(64), nullable=False),
    Column("width", Integer, nullable=False),
    Column("height", Integer, nullable=False),
    Column("created_at", Float, nullable=False),
)

unknown_cluster = Table(
    "unknown_cluster",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("first_seen", Float, nullable=False),
    Column("last_seen", Float, nullable=False),
    Column("n_visits", Integer, nullable=False, default=1),
    Column("centroid", LargeBinary, nullable=False),
    Column("model_id", String(64), nullable=False),
    Index("ix_unknown_cluster_last_seen", "last_seen"),
)

event = Table(
    "event",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("ts_start", Float, nullable=False),
    Column("ts_end", Float, nullable=True),
    Column("camera_id", String(64), nullable=False),
    Column("type", String(32), nullable=False),
    Column("zone", String(64), nullable=True),
    Column("person_id", Integer, ForeignKey("person.id", ondelete="SET NULL"), nullable=True),
    Column(
        "tracklet_id",
        Integer,
        ForeignKey("tracklet.id", ondelete="SET NULL"),
        nullable=True,
    ),
    Column(
        "unknown_cluster_id",
        Integer,
        ForeignKey("unknown_cluster.id", ondelete="SET NULL"),
        nullable=True,
    ),
    Column("score", Float, nullable=True),
    Column(
        "snapshot_id",
        Integer,
        ForeignKey("snapshot.id", ondelete="SET NULL"),
        nullable=True,
    ),
    Column("dedupe_key", String(128), nullable=True),
    Index("ix_event_ts_start", "ts_start"),
    Index("ix_event_camera_ts", "camera_id", "ts_start"),
    Index("ix_event_type_ts", "type", "ts_start"),
    Index("ix_event_dedupe", "dedupe_key", unique=True),
    Index("ix_event_person_ts", "person_id", "ts_start"),
    Index("ix_event_tracklet", "tracklet_id"),
    Index("ix_event_snapshot", "snapshot_id"),
    Index("ix_event_unknown_cluster", "unknown_cluster_id"),
)

notification = Table(
    "notification",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("event_id", Integer, ForeignKey("event.id", ondelete="SET NULL"), nullable=True),
    Column("channel", String(32), nullable=False),
    Column("status", String(32), nullable=False),
    Column("reason", String(64), nullable=True),
    Column("created_at", Float, nullable=False),
    Column("attempts", Integer, nullable=False, default=0),
    Column("error", Text, nullable=True),
    Column("updated_at", Float, nullable=False, default=0.0),
    Index("ix_notification_created", "created_at"),
)

recording_segment = Table(
    "recording_segment",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("camera_id", String(64), nullable=False),
    Column("path", Text, nullable=False),
    Column("start_ts", Float, nullable=False),
    Column("end_ts", Float, nullable=False),
    Column("duration", Float, nullable=False, default=0.0),
    Column("size_bytes", Integer, nullable=False, default=0),
    Column("codec", String(32), nullable=False, default=""),
    Column("width", Integer, nullable=False, default=0),
    Column("height", Integer, nullable=False, default=0),
    Column("has_audio", Integer, nullable=False, default=0),
    Column("has_motion", Integer, nullable=False, default=0),
    Column("has_event", Integer, nullable=False, default=0),
    Column("locked", Integer, nullable=False, default=0),
    Column("state", String(32), nullable=False, default="ready"),
    Column("created_at", Float, nullable=False),
    Index("ix_recording_segment_camera_start", "camera_id", "start_ts"),
    Index("ix_recording_segment_camera_end", "camera_id", "end_ts", "start_ts"),
    Index("ix_recording_segment_start", "start_ts"),
    Index("ix_recording_segment_path", "path", unique=True),
)

user = Table(
    "user",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("username", String(64), nullable=False, unique=True),
    Column("password_hash", Text, nullable=False),
    Column("role", String(16), nullable=False, default="viewer"),
    Column("enabled", Integer, nullable=False, default=1),
    Column("created_at", Float, nullable=False),
    Column("updated_at", Float, nullable=False),
    Column("last_login_at", Float, nullable=True),
    Column("totp_secret_enc", Text, nullable=True),
    Column("totp_enabled", Integer, nullable=False, default=0),
    Column("totp_last_step", Integer, nullable=True),
)

user_recovery_code = Table(
    "user_recovery_code",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("user_id", Integer, ForeignKey("user.id", ondelete="CASCADE"), nullable=False),
    Column("code_hash", String(64), nullable=False),
    Column("used_at", Float, nullable=True),
    Column("created_at", Float, nullable=False),
    Index("ix_user_recovery_code_user", "user_id"),
    Index("ix_user_recovery_code_hash", "code_hash"),
)

session = Table(
    "session",
    metadata,
    Column("token_hash", String(64), primary_key=True),
    Column("user_id", Integer, ForeignKey("user.id", ondelete="CASCADE"), nullable=False),
    Column("csrf_token", String(64), nullable=False),
    Column("created_at", Float, nullable=False),
    Column("expires_at", Float, nullable=False),
    Column("last_seen_at", Float, nullable=False),
    Column("ip", String(64), nullable=True),
    Column("user_agent", Text, nullable=True),
    Index("ix_session_user", "user_id"),
    Index("ix_session_expires", "expires_at"),
)

api_key = Table(
    "api_key",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("name", String(128), nullable=False),
    Column("key_hash", String(64), nullable=False, unique=True),
    Column("prefix", String(16), nullable=False),
    Column("role", String(16), nullable=False, default="viewer"),
    Column("scopes", Text, nullable=True),
    Column("created_at", Float, nullable=False),
    Column("expires_at", Float, nullable=True),
    Column("last_used_at", Float, nullable=True),
    Column("revoked_at", Float, nullable=True),
    Index("ix_api_key_hash", "key_hash", unique=True),
)

audit_log = Table(
    "audit_log",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("ts", Float, nullable=False),
    Column("user_id", Integer, ForeignKey("user.id", ondelete="SET NULL"), nullable=True),
    Column("username", String(64), nullable=True),
    Column("action", String(64), nullable=False),
    Column("target", String(255), nullable=False, default=""),
    Column("detail", Text, nullable=True),
    Column("ip", String(64), nullable=True),
    Index("ix_audit_log_ts", "ts"),
    Index("ix_audit_log_action_ts", "action", "ts"),
)


def _prepare_sqlite_file(path: Path) -> None:
    if str(path) == ":memory:":
        return
    if str(path.parent) not in ("", "."):
        private_dir(path.parent)
    if not path.exists():
        try:
            descriptor = os.open(
                str(path), os.O_RDWR | os.O_CREAT | os.O_EXCL, 0o600
            )
        except FileExistsError:
            pass
        else:
            os.close(descriptor)
    private_file(path, 0o600)


def _private_sidecars(path: Path) -> None:
    if str(path) == ":memory:":
        return
    for suffix in ("", "-wal", "-shm", "-journal"):
        candidate = Path(str(path) + suffix)
        if candidate.exists():
            private_file(candidate, 0o600)


def make_engine(path: Union[str, Path]) -> Engine:
    target = Path(path)
    _prepare_sqlite_file(target)
    engine = create_engine(
        "sqlite:///%s" % str(target),
        future=True,
        connect_args={"timeout": 10},
    )

    @sa_event.listens_for(engine, "connect")
    def _set_sqlite_pragmas(dbapi_connection, _record):  # pragma: no cover - driver hook
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute("PRAGMA synchronous=NORMAL")
        cursor.execute("PRAGMA busy_timeout=10000")
        cursor.close()
        _private_sidecars(target)

    return engine


# Columns added in schema 2. Older databases get them through ALTER TABLE so
# an upgrade keeps existing people, photos, and events intact.
PERSON_MIGRATIONS = (
    ("alias", "TEXT"),
    ("role", "VARCHAR(32) NOT NULL DEFAULT 'resident'"),
    ("notify_enabled", "INTEGER NOT NULL DEFAULT 1"),
    ("watchlist", "INTEGER NOT NULL DEFAULT 0"),
    ("threshold_override", "FLOAT"),
    ("avatar_path", "TEXT"),
)


def _migrate_person_columns(engine: Engine) -> None:
    with engine.connect() as conn:
        existing = {
            row[1]
            for row in conn.exec_driver_sql("PRAGMA table_info(person)").fetchall()
        }
    if not existing:
        return
    with engine.begin() as conn:
        for name, declaration in PERSON_MIGRATIONS:
            if name in existing:
                continue
            conn.exec_driver_sql(
                "ALTER TABLE person ADD COLUMN %s %s" % (name, declaration)
            )


NOTIFICATION_MIGRATIONS = (
    ("attempts", "INTEGER NOT NULL DEFAULT 0"),
    ("error", "TEXT"),
    ("updated_at", "FLOAT NOT NULL DEFAULT 0"),
)

USER_MIGRATIONS = (
    ("totp_secret_enc", "TEXT"),
    ("totp_enabled", "INTEGER NOT NULL DEFAULT 0"),
    ("totp_last_step", "INTEGER"),
)


def _migrate_table_columns(engine: Engine, table_name: str, migrations) -> None:
    with engine.connect() as conn:
        existing = {
            row[1]
            for row in conn.exec_driver_sql(
                "PRAGMA table_info(%s)" % table_name
            ).fetchall()
        }
    if not existing:
        return
    with engine.begin() as conn:
        for name, declaration in migrations:
            if name in existing:
                continue
            conn.exec_driver_sql(
                "ALTER TABLE %s ADD COLUMN %s %s"
                % (table_name, name, declaration)
            )


def _ensure_indexes(engine: Engine) -> None:
    with engine.begin() as conn:
        for table in metadata.sorted_tables:
            for index in table.indexes:
                index.create(conn, checkfirst=True)


def _backup_before_migration(path: Path):
    """Create a private backup before upgrading an existing database schema."""
    try:
        if not path.is_file() or path.stat().st_size <= 0:
            return None
        connection = sqlite3.connect(str(path))
        try:
            tables = {
                str(row[0])
                for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()
            }
            if not tables:
                return None
            version = None
            if "schema_meta" in tables:
                found = connection.execute(
                    "SELECT value FROM schema_meta WHERE key='schema_version'"
                ).fetchone()
                version = str(found[0]) if found else None
            if version == SCHEMA_VERSION:
                return None
            target = path.with_name(
                "%s.pre-migrate-v%s-%s.bak"
                % (
                    path.name,
                    version or "legacy",
                    time.strftime("%Y%m%d-%H%M%S"),
                )
            )
            destination = sqlite3.connect(str(target))
            try:
                connection.backup(destination)
            finally:
                destination.close()
        finally:
            connection.close()
        private_file(target, 0o600)
        return target
    except (sqlite3.Error, OSError):
        return None


def create_schema(engine: Engine) -> Engine:
    database = engine.url.database
    if database and database != ":memory:":
        parent = Path(database).parent
        if str(parent) not in ("", "."):
            private_dir(parent)
        _backup_before_migration(Path(database))
    metadata.create_all(engine)
    _ensure_indexes(engine)
    _migrate_person_columns(engine)
    _migrate_table_columns(engine, "notification", NOTIFICATION_MIGRATIONS)
    _migrate_table_columns(engine, "user", USER_MIGRATIONS)
    # create_all does not add columns to an existing table; create indexes that
    # reference migrated columns only after those columns exist.
    _ensure_indexes(engine)
    with engine.begin() as conn:
        conn.execute(
            sqlite_insert(schema_meta)
            .values(key="schema_version", value=SCHEMA_VERSION)
            .on_conflict_do_update(
                index_elements=["key"], set_={"value": SCHEMA_VERSION}
            )
        )
    if database and database != ":memory:":
        _private_sidecars(Path(database))
    return engine
