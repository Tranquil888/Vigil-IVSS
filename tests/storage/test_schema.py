import pytest
from sqlalchemy import inspect

from vigil.storage.schema import EXPECTED_TABLES, create_schema, make_engine


@pytest.fixture()
def engine(tmp_path):
    eng = make_engine(tmp_path / "vigil.db")
    create_schema(eng)
    return eng


def test_schema_creates_every_table(engine):
    names = set(inspect(engine).get_table_names())
    assert EXPECTED_TABLES.issubset(names)


def test_schema_is_idempotent(engine):
    create_schema(engine)
    create_schema(engine)
    assert "event" in inspect(engine).get_table_names()


def test_event_indexes_exist(engine):
    names = {index["name"] for index in inspect(engine).get_indexes("event")}
    assert "ix_event_ts_start" in names
    assert "ix_event_camera_ts" in names
    assert "ix_event_type_ts" in names
    assert "ix_event_dedupe" in names


def test_schema_2_person_columns_exist(engine):
    columns = {column["name"] for column in inspect(engine).get_columns("person")}
    assert {
        "alias",
        "role",
        "notify_enabled",
        "watchlist",
        "threshold_override",
        "avatar_path",
    }.issubset(columns)


def test_schema_4_creates_the_role_table_and_performance_indexes(engine):
    from vigil.storage.schema import role

    assert "role" in inspect(engine).get_table_names()
    with engine.connect() as conn:
        version = conn.exec_driver_sql(
            "SELECT value FROM schema_meta WHERE key='schema_version'"
        ).scalar()
    assert version == "4"
    assert {"slug", "label", "alert", "created_at"} <= {
        column["name"] for column in inspect(engine).get_columns(role.name)
    }
    embedding_indexes = {
        index["name"] for index in inspect(engine).get_indexes("embedding")
    }
    event_indexes = {
        index["name"] for index in inspect(engine).get_indexes("event")
    }
    assert "ix_embedding_model_person" in embedding_indexes
    assert {
        "ix_event_person_ts",
        "ix_event_tracklet",
        "ix_event_snapshot",
        "ix_event_unknown_cluster",
    } <= event_indexes


def test_create_schema_adds_missing_indexes_to_an_existing_database(tmp_path):
    path = tmp_path / "old.db"
    engine = create_schema(make_engine(path))
    with engine.begin() as conn:
        conn.exec_driver_sql("DROP INDEX ix_embedding_model_person")
        conn.exec_driver_sql("DROP INDEX ix_event_person_ts")
    create_schema(engine)
    embedding_indexes = {
        index["name"] for index in inspect(engine).get_indexes("embedding")
    }
    event_indexes = {
        index["name"] for index in inspect(engine).get_indexes("event")
    }
    assert "ix_embedding_model_person" in embedding_indexes
    assert "ix_event_person_ts" in event_indexes


def test_schema_migrates_a_version_1_person_table(tmp_path):
    engine = make_engine(tmp_path / "old.db")
    with engine.begin() as conn:
        conn.exec_driver_sql(
            "CREATE TABLE person ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT, name VARCHAR(128) NOT NULL, "
            "notes TEXT, enabled INTEGER NOT NULL DEFAULT 1, "
            "created_at FLOAT NOT NULL, updated_at FLOAT NOT NULL)"
        )
        conn.exec_driver_sql(
            "INSERT INTO person (name, notes, enabled, created_at, updated_at) "
            "VALUES ('Old row', NULL, 1, 1.0, 1.0)"
        )

    create_schema(engine)

    columns = {column["name"] for column in inspect(engine).get_columns("person")}
    assert {"alias", "role", "notify_enabled", "watchlist", "avatar_path"} <= columns
    with engine.connect() as conn:
        row = conn.exec_driver_sql(
            "SELECT name, role, notify_enabled, watchlist FROM person"
        ).one()
    assert tuple(row) == ("Old row", "resident", 1, 0)


def test_foreign_keys_are_on(engine):
    with engine.connect() as conn:
        assert conn.exec_driver_sql("PRAGMA foreign_keys").scalar() == 1


def test_journal_mode_is_wal(engine):
    with engine.connect() as conn:
        assert conn.exec_driver_sql("PRAGMA journal_mode").scalar().lower() == "wal"
