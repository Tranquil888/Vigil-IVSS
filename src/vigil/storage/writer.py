"""The single writer for event rows. Consumes the bus, never blocks producers."""

from __future__ import annotations

import logging
import threading
import time
from pathlib import Path
from typing import Any, Union

from sqlalchemy import select
from sqlalchemy.engine import Engine

from ..core.bus import EventBus
from ..core.records import EventRecord, NotificationRecord
from .schema import (
    create_schema,
    event as event_table,
    make_engine,
    notification as notification_table,
    snapshot as snapshot_table,
    tracklet as tracklet_table,
    unknown_cluster as unknown_cluster_table,
)

log = logging.getLogger(__name__)


class DBWriterThread(threading.Thread):
    def __init__(
        self,
        bus: EventBus,
        db_path: Union[str, Path],
        queue_size: int = 4096,
        retention_days: float = 0,
        prune_interval_s: float = 3600.0,
        snapshots_root: Path | None = None,
    ) -> None:
        super().__init__(name="vigil-db-writer", daemon=True)
        self.db_path = Path(db_path)
        self.snapshots_root = (
            Path(snapshots_root)
            if snapshots_root is not None
            else self.db_path.parent / "snapshots"
        )
        self._queue = bus.subscribe(queue_size)
        self._stop_event = threading.Event()
        self.retention_days = float(retention_days or 0)
        self.prune_interval_s = float(prune_interval_s)
        self._last_prune = 0.0
        self.inserted = 0
        self.duplicates = 0
        self.merged = 0
        self.pruned = 0
        self.errors = 0
        self.batches = 0

    def run(self) -> None:
        engine = make_engine(self.db_path)
        create_schema(engine)
        try:
            self._maybe_prune(engine)
            while not self._stop_event.is_set():
                record = self._queue.get(timeout=0.2)
                if record is not None:
                    self._handle_batch(engine, self._drain_batch(record))
                self._maybe_prune(engine)
            while True:
                record = self._queue.get(timeout=0)
                if record is None:
                    break
                self._handle_batch(engine, self._drain_batch(record))
        finally:
            engine.dispose()

    def _drain_batch(self, first: Any, limit: int = 128) -> list:
        batch = [first]
        while len(batch) < limit:
            record = self._queue.get(timeout=0)
            if record is None:
                break
            batch.append(record)
        return batch

    def set_retention_days(self, days) -> None:
        value = float(days or 0)
        if value != self.retention_days:
            self.retention_days = value
            self._last_prune = 0.0

    def _maybe_prune(self, engine: Engine) -> None:
        if self.retention_days <= 0:
            return
        now = time.time()
        if self._last_prune and now - self._last_prune < self.prune_interval_s:
            return
        self._last_prune = now
        try:
            self.pruned += self._prune(engine, now)
        except Exception:
            self.errors += 1
            log.exception("event retention failed", extra={"event": "db.prune_failed"})

    def _prune(self, engine: Engine, now: float) -> int:
        if self.retention_days <= 0:
            return 0
        cutoff = now - 86400.0 * self.retention_days
        snapshot_paths = []
        with engine.begin() as conn:
            removed = int(
                conn.execute(
                    event_table.delete().where(event_table.c.ts_start < cutoff)
                ).rowcount
                or 0
            )

            orphan_snapshots = ~snapshot_table.c.id.in_(
                select(event_table.c.snapshot_id).where(
                    event_table.c.snapshot_id.is_not(None)
                )
            )
            snapshot_paths = [
                row[0]
                for row in conn.execute(
                    select(snapshot_table.c.path).where(orphan_snapshots)
                )
            ]
            conn.execute(snapshot_table.delete().where(orphan_snapshots))

            orphan_tracklets = ~tracklet_table.c.id.in_(
                select(event_table.c.tracklet_id).where(
                    event_table.c.tracklet_id.is_not(None)
                )
            )
            conn.execute(tracklet_table.delete().where(orphan_tracklets))

            orphan_clusters = ~unknown_cluster_table.c.id.in_(
                select(event_table.c.unknown_cluster_id).where(
                    event_table.c.unknown_cluster_id.is_not(None)
                )
            )
            conn.execute(unknown_cluster_table.delete().where(orphan_clusters))

            conn.execute(
                notification_table.delete().where(
                    notification_table.c.created_at < cutoff
                )
            )

        for path in snapshot_paths:
            try:
                root = self.snapshots_root.resolve()
                candidate = Path(path)
                if not candidate.is_absolute():
                    candidate = root / candidate
                candidate = candidate.resolve()
                candidate.relative_to(root)
                candidate.unlink()
            except (OSError, ValueError):
                pass
        return removed

    def _handle_record(self, engine: Engine, record: Any) -> None:
        self._handle_batch(engine, [record])

    def _handle_batch(self, engine: Engine, batch: list) -> None:
        valid = []
        for record in batch:
            if isinstance(record, (EventRecord, NotificationRecord)):
                valid.append(record)
            else:
                self.errors += 1
                log.warning(
                    "db writer ignored an unknown record",
                    extra={"event": "db.unknown_record"},
                )
        if not valid:
            return
        self.batches += 1
        before = (self.inserted, self.duplicates, self.merged, self.errors)
        try:
            with engine.begin() as conn:
                self._write_batch(conn, valid)
        except Exception:
            self.inserted, self.duplicates, self.merged, self.errors = before
            if len(valid) == 1:
                self.errors += 1
                log.exception(
                    "db write failed", extra={"event": "db.write_failed"}
                )
                return
            log.exception(
                "db batch failed; retrying records",
                extra={"event": "db.batch_failed"},
            )
            for record in valid:
                try:
                    with engine.begin() as conn:
                        self._write_batch(conn, [record])
                except Exception:
                    self.errors += 1
                    log.exception(
                        "db write failed",
                        extra={"event": "db.write_failed"},
                    )

    def _write_batch(self, conn, records: list) -> None:
        existing_map = {}
        keys = [
            record.dedupe_key
            for record in records
            if isinstance(record, EventRecord) and record.dedupe_key
        ]
        if keys:
            rows = conn.execute(
                select(
                    event_table.c.id,
                    event_table.c.ts_end,
                    event_table.c.dedupe_key,
                ).where(event_table.c.dedupe_key.in_(keys))
            ).all()
            existing_map = {
                row.dedupe_key: (row.id, row.ts_end) for row in rows
            }
        simple_events = []
        simple_notifications = []
        for record in records:
            if isinstance(record, NotificationRecord):
                now = time.time()
                simple_notifications.append(
                    {
                        "event_id": record.event_id,
                        "channel": record.channel,
                        "status": record.status,
                        "reason": record.reason,
                        "attempts": int(getattr(record, "attempts", 0) or 0),
                        "error": getattr(record, "error", None),
                        "created_at": now,
                        "updated_at": now,
                    }
                )
                continue
            detail = record.detail or {}
            simple = (
                not record.dedupe_key
                and record.tracklet_id is None
                and record.snapshot_id is None
                and record.unknown_cluster_id is None
                and not detail.get("tracklet")
                and not detail.get("snapshot")
                and not detail.get("unknown_cluster")
            )
            if simple:
                simple_events.append(
                    {
                        "ts_start": record.ts_start,
                        "ts_end": record.ts_end,
                        "camera_id": record.camera_id,
                        "type": record.type,
                        "zone": record.zone,
                        "person_id": record.person_id,
                        "tracklet_id": None,
                        "unknown_cluster_id": None,
                        "score": record.score,
                        "snapshot_id": None,
                        "dedupe_key": None,
                    }
                )
                continue
            self._write_event(conn, record, existing_map)
        if simple_events:
            conn.execute(event_table.insert(), simple_events)
            self.inserted += len(simple_events)
        if simple_notifications:
            conn.execute(notification_table.insert(), simple_notifications)

    def _write_event(self, conn, record: EventRecord, existing_map=None) -> None:
        detail = record.detail or {}
        if record.dedupe_key:
            if existing_map is not None:
                existing = existing_map.get(record.dedupe_key)
            else:
                row = conn.execute(
                    select(event_table.c.id, event_table.c.ts_end).where(
                        event_table.c.dedupe_key == record.dedupe_key
                    )
                ).first()
                existing = (row.id, row.ts_end) if row is not None else None
            if existing is not None:
                self.duplicates += 1
                effective_end = self._merge_visit(
                    conn, existing[0], existing[1], record
                )
                if existing_map is not None and record.dedupe_key:
                    existing_map[record.dedupe_key] = (
                        existing[0],
                        effective_end,
                    )
                return

        tracklet_id = record.tracklet_id
        tracklet_values = detail.get("tracklet")
        if tracklet_values:
            result = conn.execute(tracklet_table.insert().values(**tracklet_values))
            tracklet_id = result.inserted_primary_key[0]

        snapshot_id = record.snapshot_id
        snapshot_values = detail.get("snapshot")
        if snapshot_values:
            result = conn.execute(snapshot_table.insert().values(**snapshot_values))
            snapshot_id = result.inserted_primary_key[0]

        cluster_id = record.unknown_cluster_id
        cluster_values = detail.get("unknown_cluster")
        if cluster_values:
            cluster_id = self._upsert_cluster(conn, cluster_values)
        elif cluster_id is not None:
            conn.execute(
                unknown_cluster_table.update()
                .where(unknown_cluster_table.c.id == cluster_id)
                .values(
                    last_seen=record.ts_end or record.ts_start,
                    n_visits=unknown_cluster_table.c.n_visits + 1,
                )
            )

        result = conn.execute(
            event_table.insert().values(
                ts_start=record.ts_start,
                ts_end=record.ts_end,
                camera_id=record.camera_id,
                type=record.type,
                zone=record.zone,
                person_id=record.person_id,
                tracklet_id=tracklet_id,
                unknown_cluster_id=cluster_id,
                score=record.score,
                snapshot_id=snapshot_id,
                dedupe_key=record.dedupe_key,
            )
        )
        self.inserted += 1
        if existing_map is not None and record.dedupe_key:
            existing_map[record.dedupe_key] = (
                int(result.inserted_primary_key[0]),
                record.ts_end,
            )

    def _merge_visit(
        self, conn, existing_id: int, existing_ts_end, record: EventRecord
    ):
        """Fold a later tracklet of the same unknown visit into one event row."""
        if record.unknown_cluster_id is None:
            return existing_ts_end
        self.merged += 1
        end = record.ts_end or record.ts_start
        conn.execute(
            unknown_cluster_table.update()
            .where(unknown_cluster_table.c.id == record.unknown_cluster_id)
            .values(
                last_seen=end,
                n_visits=unknown_cluster_table.c.n_visits + 1,
            )
        )
        if existing_ts_end is None or end > existing_ts_end:
            conn.execute(
                event_table.update()
                .where(event_table.c.id == existing_id)
                .values(ts_end=end)
            )
            return end
        return existing_ts_end

    @staticmethod
    def _upsert_cluster(conn, values: dict) -> int:
        result = conn.execute(unknown_cluster_table.insert().values(**values))
        return result.inserted_primary_key[0]


    def stats(self) -> dict:
        return {
            "inserted": self.inserted,
            "duplicates": self.duplicates,
            "merged": self.merged,
            "errors": self.errors,
            "batches": self.batches,
            "queued": self._queue.qsize(),
            "dropped": self._queue.dropped,
        }

    def stop(self, timeout: float = 5.0) -> None:
        self._stop_event.set()
        self._queue.close()
        if not self.is_alive():
            return
        self.join(timeout)
        if self.is_alive():
            log.warning("db writer did not stop in time", extra={"event": "db.stop_timeout"})
