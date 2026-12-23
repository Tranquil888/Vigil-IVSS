import pytest
from sqlalchemy.engine import Engine

from vigil.storage.reader import Reader
from vigil.storage.schema import create_schema, event, make_engine, person


@pytest.fixture()
def db_path(tmp_path):
    path = tmp_path / "vigil.db"
    create_schema(make_engine(path))
    return path


def insert_person(conn, person_id, name):
    conn.execute(
        person.insert().values(
            id=person_id,
            name=name,
            notes=None,
            enabled=1,
            role="resident",
            created_at=0.0,
            updated_at=0.0,
        )
    )


def insert_event(conn, event_id, ts, event_type, person_id=None):
    conn.execute(
        event.insert().values(
            id=event_id,
            ts_start=ts,
            ts_end=ts + 1,
            camera_id="front",
            type=event_type,
            person_id=person_id,
            dedupe_key="seed-%d" % event_id,
        )
    )


def test_reader_alerts_only_filters_before_sql_limit(db_path):
    engine = make_engine(db_path)
    with engine.begin() as conn:
        insert_person(conn, 2, "Bob")
        insert_person(conn, 3, "Cat")
        insert_event(conn, 1, 4.0, "motion")
        insert_event(conn, 2, 3.0, "known_face", person_id=2)
        insert_event(conn, 3, 2.0, "uncertain_face")
        insert_event(conn, 4, 1.0, "known_face", person_id=3)
    reader = Reader(db_path)
    try:
        newest = reader.events(limit=2)
        assert [row["id"] for row in newest] == [1, 2]

        alerts = reader.events(
            limit=2, alerts_only=True, alert_person_ids={3}
        )
        assert [row["id"] for row in alerts] == [3, 4]
    finally:
        reader.close()


def test_reader_alerts_only_with_no_alert_people_still_keeps_unknowns(db_path):
    engine = make_engine(db_path)
    with engine.begin() as conn:
        insert_person(conn, 2, "Bob")
        insert_event(conn, 1, 3.0, "motion")
        insert_event(conn, 2, 2.0, "known_face", person_id=2)
        insert_event(conn, 3, 1.0, "stranger")
    reader = Reader(db_path)
    try:
        alerts = reader.events(limit=10, alerts_only=True, alert_person_ids=[])
        assert [row["id"] for row in alerts] == [3]
    finally:
        reader.close()
