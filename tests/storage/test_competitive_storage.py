import time

import pytest
from sqlalchemy import inspect

from vigil.storage.audit import AuditStore
from vigil.storage.auth import (
    AuthStore,
    hash_password,
    has_permission,
    verify_password,
)
from vigil.storage.clusters import ClusterStore
from vigil.storage.recordings import RecordingStore
from vigil.storage.schema import (
    EXPECTED_TABLES,
    SCHEMA_VERSION,
    create_schema,
    make_engine,
    unknown_cluster,
)


@pytest.fixture()
def engine(tmp_path):
    eng = make_engine(tmp_path / "vigil.db")
    create_schema(eng)
    return eng


def test_schema_v6_has_new_tables_and_version(engine):
    names = set(inspect(engine).get_table_names())
    assert {
        "recording_segment",
        "user",
        "session",
        "api_key",
        "audit_log",
    } <= names
    assert EXPECTED_TABLES <= names
    with engine.connect() as conn:
        version = conn.exec_driver_sql(
            "SELECT value FROM schema_meta WHERE key='schema_version'"
        ).scalar()
    assert version == SCHEMA_VERSION == "7"


def test_schema_migrates_notification_columns_on_existing_db(tmp_path):
    eng = make_engine(tmp_path / "old.db")
    with eng.begin() as conn:
        conn.exec_driver_sql(
            "CREATE TABLE notification ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT, event_id INTEGER, "
            "channel VARCHAR(32) NOT NULL, status VARCHAR(32) NOT NULL, "
            "reason VARCHAR(64), created_at FLOAT NOT NULL)"
        )
    create_schema(eng)
    columns = {
        column["name"] for column in inspect(eng).get_columns("notification")
    }
    assert {"attempts", "error", "updated_at"} <= columns


def test_recording_store_round_trip_and_overlap_query(engine):
    store = RecordingStore(engine)
    first = store.add(
        "front",
        "recordings/front/2026-12-24/10/00-00.mp4",
        100.0,
        110.0,
        size_bytes=1234,
        codec="h264",
        width=1920,
        height=1080,
        has_motion=True,
    )
    second = store.add(
        "front",
        "recordings/front/2026-12-24/10/00-10.mp4",
        110.0,
        120.0,
        size_bytes=2000,
        has_event=True,
    )
    other = store.add(
        "gate",
        "recordings/gate/2026-12-24/10/00-00.mp4",
        105.0,
        115.0,
    )
    assert store.count() == 3
    assert store.count("front") == 2
    assert store.total_bytes() == 3234
    assert [row["id"] for row in store.segments("front", 112.0, 115.0)] == [
        second
    ]
    assert [row["id"] for row in store.segments("front", 100.0, 120.0)] == [
        first,
        second,
    ]
    assert store.get(other)["camera_id"] == "gate"
    # Re-adding the same path updates rather than duplicating the row.
    same = store.add(
        "front",
        "recordings/front/2026-12-24/10/00-00.mp4",
        100.0,
        111.0,
        size_bytes=1500,
    )
    assert same == first
    assert store.get(first)["size_bytes"] == 1500
    assert store.get(first)["end_ts"] == 111.0


def test_recording_store_flags_and_delete(engine):
    store = RecordingStore(engine)
    seg = store.add("front", "recordings/front/a.mp4", 1.0, 11.0)
    store.update_flags(seg, has_motion=True, has_event=True, locked=True)
    row = store.get(seg)
    assert row["has_motion"] == 1
    assert row["has_event"] == 1
    assert row["locked"] == 1
    assert store.oldest(unlocked_only=True) == []
    assert store.oldest(unlocked_only=False)[0]["id"] == seg
    assert store.delete(seg) == "recordings/front/a.mp4"
    assert store.get(seg) is None
    assert store.delete(seg) is None


def test_password_hash_is_salted_and_verifies():
    first = hash_password("correct horse battery")
    second = hash_password("correct horse battery")
    assert first != second
    assert first.startswith("scrypt$")
    assert "correct horse" not in first
    assert verify_password("correct horse battery", first)
    assert not verify_password("wrong", first)
    with pytest.raises(ValueError):
        hash_password("short")


def test_auth_user_sessions_and_password_change(engine):
    store = AuthStore(engine)
    assert store.needs_setup() is True
    with pytest.raises(ValueError):
        store.create_user("root", "password123", "superuser")
    user_id = store.create_user("admin", "password123", "admin")
    assert store.needs_setup() is False
    assert store.verify("admin", "password123")["id"] == user_id
    assert store.verify("admin", "wrong") is None
    assert store.verify("missing", "password123") is None
    assert all("password" not in key for key in store.list_users()[0])

    session = store.create_session(user_id, ttl_s=60, ip="127.0.0.1")
    assert session["token"] not in str(store.session(session["token"]))
    found = store.session(session["token"])
    assert found["username"] == "admin"
    assert found["csrf_token"] == session["csrf_token"]
    assert "password_hash" not in found

    store.set_password(user_id, "newpassword456")
    assert store.session(session["token"]) is None
    assert store.verify("admin", "password123") is None
    assert store.verify("admin", "newpassword456") is not None


def test_auth_expired_and_disabled_sessions(engine):
    clock = [1000.0]
    store = AuthStore(engine, clock=lambda: clock[0])
    user_id = store.create_user("admin", "password123", "admin")
    session = store.create_session(user_id, ttl_s=10)
    clock[0] = 1011.0
    assert store.session(session["token"]) is None
    store.create_user("admin2", "password123", "admin")
    session2 = store.create_session(user_id, ttl_s=100)
    store.set_enabled(user_id, False)
    assert store.verify("admin", "password123") is None
    assert store.session(session2["token"]) is None


def test_api_keys_are_hashed_scoped_and_revocable(engine):
    store = AuthStore(engine)
    user_id = store.create_user("admin", "password123", "admin")
    created = store.create_api_key("automation", "viewer", scopes=["live.view"])
    assert created["token"].startswith("vg_")
    assert "token_hash" not in created
    assert store.api_key(created["token"])["scopes"] == ["live.view"]
    assert store.api_key("vg_not_a_real_token") is None
    assert store.has_api_permission(created["token"], "live.view")
    assert not store.has_api_permission(created["token"], "settings.edit")
    assert store.list_api_keys()[0]["name"] == "automation"
    assert "key_hash" not in store.list_api_keys()[0]
    store.revoke_api_key(created["id"])
    assert store.api_key(created["token"]) is None
    assert has_permission("admin", "users.manage")
    assert has_permission("operator", "recordings.export")
    assert not has_permission("viewer", "settings.edit")
    assert not has_permission("unknown", "live.view")
    assert user_id > 0


def test_audit_log_append_list_and_redaction_safe_json(engine):
    store = AuditStore(engine)
    store.record("login", "admin", {"ip": "127.0.0.1"}, username="admin")
    store.record("config.change", "config.toml", {"keys": ["api"]}, username="admin")
    rows = store.list()
    assert [row["action"] for row in rows] == ["config.change", "login"]
    assert rows[0]["detail"] == {"keys": ["api"]}
    assert store.list(action="login")[0]["username"] == "admin"
    assert store.count() == 2


def test_cluster_merge_and_privacy_delete(engine):
    from vigil.storage.embeddings import to_blob
    from vigil.storage.schema import event, snapshot

    store = ClusterStore(engine)
    now = time.time()
    with engine.begin() as conn:
        conn.execute(
            unknown_cluster.insert(),
            [
                {
                    "id": 1,
                    "first_seen": 100.0,
                    "last_seen": 110.0,
                    "n_visits": 2,
                    "centroid": to_blob([1.0, 0.0]),
                    "model_id": "m1",
                },
                {
                    "id": 2,
                    "first_seen": 120.0,
                    "last_seen": 130.0,
                    "n_visits": 3,
                    "centroid": to_blob([0.0, 1.0]),
                    "model_id": "m1",
                },
            ],
        )
        conn.execute(
            snapshot.insert(),
            [
                {
                    "id": 1,
                    "path": "snapshots/a.jpg",
                    "sha256": "a" * 64,
                    "width": 10,
                    "height": 10,
                    "created_at": now,
                },
                {
                    "id": 2,
                    "path": "snapshots/b.jpg",
                    "sha256": "b" * 64,
                    "width": 10,
                    "height": 10,
                    "created_at": now,
                },
            ],
        )
        conn.execute(
            event.insert(),
            [
                {
                    "ts_start": 100.0,
                    "camera_id": "front",
                    "type": "stranger",
                    "unknown_cluster_id": 1,
                    "snapshot_id": 1,
                },
                {
                    "ts_start": 120.0,
                    "camera_id": "front",
                    "type": "stranger",
                    "unknown_cluster_id": 2,
                    "snapshot_id": 2,
                },
            ],
        )
    assert len(store.list()) == 2
    merged = store.merge(1, 2)
    assert merged["id"] == 2
    assert merged["first_seen"] == 100.0
    assert merged["last_seen"] == 130.0
    assert merged["n_visits"] == 5
    assert len(store.list()) == 1
    with engine.connect() as conn:
        assert {
            row[0]
            for row in conn.exec_driver_sql(
                "SELECT unknown_cluster_id FROM event"
            ).fetchall()
        } == {2}
    result = store.delete(2, delete_events=True, delete_snapshots=True)
    assert result["deleted_cluster"] is True
    assert result["deleted_events"] == 2
    assert result["snapshot_paths"] == ["snapshots/a.jpg", "snapshots/b.jpg"]
    with engine.connect() as conn:
        assert conn.exec_driver_sql("SELECT COUNT(*) FROM event").scalar() == 0
        assert conn.exec_driver_sql("SELECT COUNT(*) FROM snapshot").scalar() == 0
    with pytest.raises(ValueError):
        store.merge(99, 100)
