import time

from vigil.core.bus import EventBus
from vigil.core.records import EventRecord, EventType, NotificationRecord
from vigil.storage.reader import Reader
from vigil.storage.schema import (
    create_schema,
    event as event_table,
    make_engine,
    snapshot as snapshot_table,
    tracklet as tracklet_table,
    unknown_cluster as cluster_table,
)
from vigil.storage.writer import DBWriterThread


def wait_for(predicate, timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return False


def test_writer_persists_events_and_stops_quickly(tmp_path):
    db = tmp_path / "vigil.db"
    create_schema(make_engine(db))
    bus = EventBus()
    writer = DBWriterThread(bus, db)
    writer.start()

    for index in range(500):
        bus.publish(
            EventRecord(
                camera_id="front",
                type=EventType.MOTION,
                ts_start=float(index),
                dedupe_key="motion:%d" % index,
            )
        )

    reader = Reader(db)
    assert wait_for(lambda: reader.count_events() == 500)

    started = time.monotonic()
    writer.stop(timeout=5)
    assert time.monotonic() - started < 5
    assert not writer.is_alive()


def test_duplicate_dedupe_key_is_inserted_once(tmp_path):
    db = tmp_path / "vigil.db"
    create_schema(make_engine(db))
    bus = EventBus()
    writer = DBWriterThread(bus, db)
    writer.start()

    record = EventRecord(
        camera_id="front",
        type=EventType.STRANGER,
        ts_start=10.0,
        dedupe_key="stranger:1:0",
    )
    bus.publish(record)
    bus.publish(record)

    reader = Reader(db)
    assert wait_for(lambda: reader.count_events() == 1)
    time.sleep(0.1)
    assert reader.count_events() == 1
    writer.stop()


def test_a_second_tracklet_in_one_unknown_visit_merges_into_one_row(tmp_path):
    db = tmp_path / "vigil.db"
    create_schema(make_engine(db))
    bus = EventBus()
    writer = DBWriterThread(bus, db)
    writer.start()

    bus.publish(
        EventRecord(
            camera_id="front",
            type=EventType.STRANGER,
            ts_start=10.0,
            ts_end=10.0,
            unknown_cluster_id=1,
            dedupe_key="stranger:front:1:10.000",
            detail={
                "unknown_cluster": {
                    "first_seen": 10.0,
                    "last_seen": 10.0,
                    "n_visits": 1,
                    "centroid": b"1234",
                    "model_id": "test",
                }
            },
        )
    )
    bus.publish(
        EventRecord(
            camera_id="front",
            type=EventType.STRANGER,
            ts_start=20.0,
            ts_end=22.0,
            unknown_cluster_id=1,
            dedupe_key="stranger:front:1:10.000",
        )
    )

    reader = Reader(db)
    assert wait_for(
        lambda: writer.merged == 1
        and reader.events()
        and reader.events()[0]["ts_end"] == 22.0
    )
    events = reader.events()
    assert len(events) == 1
    assert events[0]["ts_end"] == 22.0
    assert reader.unknown_clusters()[0]["n_visits"] == 2
    writer.stop()


def test_writer_stores_tracklet_attached_to_event(tmp_path):
    db = tmp_path / "vigil.db"
    engine = create_schema(make_engine(db))
    from .conftest import seed_person

    seed_person(engine, 3, "Cara")
    bus = EventBus()
    writer = DBWriterThread(bus, db)
    writer.start()

    bus.publish(
        EventRecord(
            camera_id="front",
            type=EventType.KNOWN_FACE,
            ts_start=5.0,
            person_id=3,
            dedupe_key="known:1",
            detail={
                "tracklet": {
                    "camera_id": "front",
                    "started_at": 4.0,
                    "ended_at": 6.0,
                    "decision": "known",
                    "person_id": 3,
                    "agg_score": 0.31,
                    "n_obs": 4,
                }
            },
        )
    )

    reader = Reader(db)
    assert wait_for(lambda: reader.count_events() == 1)
    assert reader.tracklets()[0]["n_obs"] == 4
    assert reader.events()[0]["tracklet_id"] is not None
    writer.stop()


def test_retention_prunes_old_events_and_releases_snapshot_files(tmp_path):
    db = tmp_path / "vigil.db"
    engine = create_schema(make_engine(db))
    (tmp_path / "snapshots").mkdir()
    snapshot_file = tmp_path / "snapshots" / "old.jpg"
    snapshot_file.write_bytes(b"old snapshot")
    outside_file = tmp_path / "outside.jpg"
    outside_file.write_bytes(b"must stay")
    created_at = time.time() - 10 * 86400.0

    with engine.begin() as conn:
        snapshot_id = conn.execute(
            snapshot_table.insert().values(
                path=str(snapshot_file),
                sha256="0" * 64,
                width=10,
                height=10,
                created_at=created_at,
            )
        ).inserted_primary_key[0]
        outside_id = conn.execute(
            snapshot_table.insert().values(
                path=str(outside_file),
                sha256="1" * 64,
                width=10,
                height=10,
                created_at=created_at,
            )
        ).inserted_primary_key[0]
        tracklet_id = conn.execute(
            tracklet_table.insert().values(
                camera_id="front",
                started_at=created_at,
                ended_at=created_at + 1,
                decision="stranger",
                n_obs=1,
            )
        ).inserted_primary_key[0]
        conn.execute(
            event_table.insert().values(
                ts_start=created_at,
                ts_end=created_at + 1,
                camera_id="front",
                type="stranger",
                tracklet_id=tracklet_id,
                snapshot_id=snapshot_id,
                dedupe_key="old-event",
            )
        )

    bus = EventBus()
    writer = DBWriterThread(bus, db, retention_days=1)
    writer.start()
    reader = Reader(db)
    try:
        assert wait_for(lambda: writer.pruned >= 1)
        assert reader.count_events() == 0
        assert not snapshot_file.exists()
        assert outside_file.exists()
    finally:
        writer.stop()


def test_notification_rows_are_written(tmp_path):
    db = tmp_path / "vigil.db"
    create_schema(make_engine(db))
    bus = EventBus()
    writer = DBWriterThread(bus, db)
    writer.start()

    bus.publish(
        NotificationRecord(
            event_id=None, channel="desktop", status="shown", body="Stranger"
        )
    )

    reader = Reader(db)
    assert wait_for(lambda: reader.count_notifications() == 1)
    writer.stop()


def test_writer_survives_a_bad_record(tmp_path):
    db = tmp_path / "vigil.db"
    create_schema(make_engine(db))
    bus = EventBus()
    writer = DBWriterThread(bus, db)
    writer.start()

    bus.publish(object())
    bus.publish(
        EventRecord(
            camera_id="front",
            type=EventType.MOTION,
            ts_start=1.0,
            dedupe_key="after-bad",
        )
    )

    reader = Reader(db)
    assert wait_for(lambda: reader.count_events() == 1)
    assert writer.errors >= 1
    writer.stop()


def test_writer_does_not_shadow_thread_internal_handle():
    assert not hasattr(DBWriterThread, "_handle")
    assert callable(getattr(DBWriterThread, "_handle_record"))


def test_writer_batches_queued_records_and_isolates_bad_ones(tmp_path):
    db = tmp_path / "vigil.db"
    create_schema(make_engine(db))
    bus = EventBus()
    writer = DBWriterThread(bus, db)
    writer.start()
    try:
        bus.publish(object())
        bus.publish(
            EventRecord(
                camera_id="front",
                type=EventType.MOTION,
                ts_start=1.0,
                dedupe_key="batch:1",
            )
        )
        bus.publish(
            NotificationRecord(
                event_id=None,
                channel="desktop",
                status="shown",
                body="One",
            )
        )
        bus.publish(
            EventRecord(
                camera_id="front",
                type=EventType.MOTION,
                ts_start=2.0,
                dedupe_key="batch:2",
            )
        )
        reader = Reader(db)
        assert wait_for(
            lambda: reader.count_events() == 2
            and reader.count_notifications() == 1
        )
        assert writer.errors >= 1
        assert writer.batches >= 1
        reader.close()
    finally:
        writer.stop()


def test_failed_batch_rolls_back_and_retries_good_records_without_duplicates(
    tmp_path,
):
    db = tmp_path / "vigil.db"
    create_schema(make_engine(db))
    bus = EventBus()
    writer = DBWriterThread(bus, db)
    writer.start()
    try:
        bus.publish(
            EventRecord(
                camera_id="front",
                type=EventType.MOTION,
                ts_start=2.0,
                dedupe_key="good:1",
            )
        )
        bus.publish(
            EventRecord(
                camera_id="front",
                type=EventType.KNOWN_FACE,
                ts_start=1.0,
                person_id=999,
                dedupe_key="bad:fk",
            )
        )
        bus.publish(
            EventRecord(
                camera_id="front",
                type=EventType.MOTION,
                ts_start=3.0,
            )
        )
        reader = Reader(db)
        assert wait_for(lambda: reader.count_events() == 2)
        assert writer.errors >= 1
        keys = {row["dedupe_key"] for row in reader.events()}
        assert "good:1" in keys
        assert "bad:fk" not in keys
        reader.close()
    finally:
        writer.stop()


def test_duplicate_merges_in_one_batch_never_move_ts_end_backwards(tmp_path):
    db = tmp_path / "vigil.db"
    engine = create_schema(make_engine(db))
    with engine.begin() as conn:
        conn.execute(
            cluster_table.insert().values(
                id=1,
                first_seen=0.0,
                last_seen=0.0,
                n_visits=1,
                centroid=b"x",
                model_id="test",
            )
        )
    bus = EventBus()
    writer = DBWriterThread(bus, db)
    writer.start()
    try:
        for end in (10.0, 22.0, 15.0):
            bus.publish(
                EventRecord(
                    camera_id="front",
                    type=EventType.STRANGER,
                    ts_start=1.0,
                    ts_end=end,
                    unknown_cluster_id=1,
                    dedupe_key="same-batch",
                )
            )
        reader = Reader(db)
        assert wait_for(lambda: writer.duplicates == 2)
        rows = reader.events()
        assert len(rows) == 1
        assert rows[0]["ts_end"] == 22.0
        reader.close()
    finally:
        writer.stop()


def test_lowering_retention_prunes_without_waiting_for_the_hour(tmp_path):
    db = tmp_path / "vigil.db"
    engine = create_schema(make_engine(db))
    old_time = time.time() - 10 * 86400.0
    with engine.begin() as conn:
        conn.execute(
            event_table.insert().values(
                ts_start=old_time,
                ts_end=old_time + 1,
                camera_id="front",
                type="motion",
                dedupe_key="old",
            )
        )
    bus = EventBus()
    writer = DBWriterThread(bus, db, retention_days=90)
    writer.start()
    reader = Reader(db)
    try:
        assert wait_for(lambda: writer._last_prune > 0)
        assert reader.count_events() == 1

        writer.set_retention_days(1)

        assert wait_for(lambda: reader.count_events() == 0, timeout=2.0)
    finally:
        reader.close()
        writer.stop()
