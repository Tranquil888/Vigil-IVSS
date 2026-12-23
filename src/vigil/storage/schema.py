"""SQLite schema. SQLAlchemy Core, no ORM, WAL, foreign keys on."""

from __future__ import annotations

import os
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

SCHEMA_VERSION = "4"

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
    Index("ix_notification_created", "created_at"),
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


def _ensure_indexes(engine: Engine) -> None:
    with engine.begin() as conn:
        for table in metadata.sorted_tables:
            for index in table.indexes:
                index.create(conn, checkfirst=True)


def create_schema(engine: Engine) -> Engine:
    database = engine.url.database
    if database and database != ":memory:":
        parent = Path(database).parent
        if str(parent) not in ("", "."):
            private_dir(parent)
    metadata.create_all(engine)
    _ensure_indexes(engine)
    _migrate_person_columns(engine)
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
