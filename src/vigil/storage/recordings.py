"""Recording segment index. The filesystem holds video, SQLite holds the index."""

from __future__ import annotations

import logging
import os
import shutil
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from sqlalchemy import and_, func, select
from sqlalchemy.engine import Engine

from .schema import recording_segment

log = logging.getLogger(__name__)
GB = 1024**3


def resolve_under(root: Path, stored: str) -> Optional[Path]:
    """Resolve an indexed path inside root; return None for traversal/escapes."""
    try:
        base = Path(root).resolve()
        candidate = Path(str(stored))
        if not candidate.is_absolute():
            candidate = base / candidate
        resolved = candidate.resolve()
        resolved.relative_to(base)
        return resolved
    except (OSError, ValueError):
        return None


class RecordingStore:
    def __init__(self, engine: Engine) -> None:
        self.engine = engine

    @staticmethod
    def _row(row) -> Dict[str, Any]:
        return dict(row._mapping)

    def add(
        self,
        camera_id: str,
        path: str,
        start_ts: float,
        end_ts: float,
        *,
        size_bytes: int = 0,
        codec: str = "",
        width: int = 0,
        height: int = 0,
        has_audio: bool = False,
        has_motion: bool = False,
        has_event: bool = False,
        locked: bool = False,
        state: str = "ready",
        duration: Optional[float] = None,
        created_at: Optional[float] = None,
    ) -> int:
        start = float(start_ts)
        end = float(end_ts)
        if end < start:
            raise ValueError("segment end_ts must not be before start_ts")
        if not str(camera_id).strip():
            raise ValueError("camera_id is required")
        if not str(path).strip():
            raise ValueError("path is required")
        length = float(duration) if duration is not None else max(0.0, end - start)
        values = {
            "camera_id": str(camera_id),
            "path": str(path),
            "start_ts": start,
            "end_ts": end,
            "duration": length,
            "size_bytes": max(0, int(size_bytes)),
            "codec": str(codec or ""),
            "width": max(0, int(width)),
            "height": max(0, int(height)),
            "has_audio": 1 if has_audio else 0,
            "has_motion": 1 if has_motion else 0,
            "has_event": 1 if has_event else 0,
            "locked": 1 if locked else 0,
            "state": str(state or "ready"),
            "created_at": float(created_at if created_at is not None else time.time()),
        }
        with self.engine.begin() as conn:
            existing = conn.execute(
                select(recording_segment.c.id).where(
                    recording_segment.c.path == values["path"]
                )
            ).first()
            if existing is not None:
                segment_id = int(existing[0])
                conn.execute(
                    recording_segment.update()
                    .where(recording_segment.c.id == segment_id)
                    .values(**values)
                )
                return segment_id
            result = conn.execute(recording_segment.insert().values(**values))
            return int(result.inserted_primary_key[0])

    def get(self, segment_id: int) -> Optional[Dict[str, Any]]:
        with self.engine.connect() as conn:
            row = conn.execute(
                select(recording_segment).where(
                    recording_segment.c.id == int(segment_id)
                )
            ).first()
        return self._row(row) if row is not None else None

    def get_by_path(self, path: str) -> Optional[Dict[str, Any]]:
        with self.engine.connect() as conn:
            row = conn.execute(
                select(recording_segment).where(
                    recording_segment.c.path == str(path)
                )
            ).first()
        return self._row(row) if row is not None else None

    def segments(
        self,
        camera_id: Optional[str] = None,
        start: Optional[float] = None,
        end: Optional[float] = None,
        *,
        limit: Optional[int] = None,
        newest_first: bool = False,
    ) -> List[Dict[str, Any]]:
        stmt = select(recording_segment)
        if camera_id:
            stmt = stmt.where(recording_segment.c.camera_id == str(camera_id))
        if start is not None:
            stmt = stmt.where(recording_segment.c.end_ts >= float(start))
        if end is not None:
            stmt = stmt.where(recording_segment.c.start_ts <= float(end))
        if newest_first:
            stmt = stmt.order_by(
                recording_segment.c.start_ts.desc(), recording_segment.c.id.desc()
            )
        else:
            stmt = stmt.order_by(
                recording_segment.c.start_ts.asc(), recording_segment.c.id.asc()
            )
        if limit is not None:
            stmt = stmt.limit(max(0, int(limit)))
        with self.engine.connect() as conn:
            return [self._row(row) for row in conn.execute(stmt)]

    def all_paths(self, camera_id: Optional[str] = None) -> set:
        stmt = select(recording_segment.c.path)
        if camera_id:
            stmt = stmt.where(recording_segment.c.camera_id == str(camera_id))
        with self.engine.connect() as conn:
            return {str(row[0]) for row in conn.execute(stmt)}

    def delete(self, segment_id: int) -> Optional[str]:
        with self.engine.begin() as conn:
            row = conn.execute(
                select(recording_segment.c.path).where(
                    recording_segment.c.id == int(segment_id)
                )
            ).first()
            if row is None:
                return None
            conn.execute(
                recording_segment.delete().where(
                    recording_segment.c.id == int(segment_id)
                )
            )
            return str(row[0])

    def delete_path(self, path: str) -> bool:
        with self.engine.begin() as conn:
            result = conn.execute(
                recording_segment.delete().where(
                    recording_segment.c.path == str(path)
                )
            )
            return bool(result.rowcount)

    def update_flags(
        self,
        segment_id: int,
        *,
        has_motion: Optional[bool] = None,
        has_event: Optional[bool] = None,
        locked: Optional[bool] = None,
        state: Optional[str] = None,
        end_ts: Optional[float] = None,
        size_bytes: Optional[int] = None,
    ) -> None:
        values: Dict[str, Any] = {}
        if has_motion is not None:
            values["has_motion"] = 1 if has_motion else 0
        if has_event is not None:
            values["has_event"] = 1 if has_event else 0
        if locked is not None:
            values["locked"] = 1 if locked else 0
        if state is not None:
            values["state"] = str(state)
        if end_ts is not None:
            values["end_ts"] = float(end_ts)
        if size_bytes is not None:
            values["size_bytes"] = max(0, int(size_bytes))
        if not values:
            return
        with self.engine.begin() as conn:
            conn.execute(
                recording_segment.update()
                .where(recording_segment.c.id == int(segment_id))
                .values(**values)
            )

    def mark_overlapping(
        self,
        camera_id: str,
        start_ts: float,
        end_ts: float,
        *,
        has_motion: Optional[bool] = None,
        has_event: Optional[bool] = None,
    ) -> int:
        values: Dict[str, Any] = {}
        if has_motion is not None:
            values["has_motion"] = 1 if has_motion else 0
        if has_event is not None:
            values["has_event"] = 1 if has_event else 0
        if not values:
            return 0
        with self.engine.begin() as conn:
            result = conn.execute(
                recording_segment.update()
                .where(
                    recording_segment.c.camera_id == str(camera_id),
                    recording_segment.c.end_ts >= float(start_ts),
                    recording_segment.c.start_ts <= float(end_ts),
                )
                .values(**values)
            )
            return int(result.rowcount or 0)

    def mark_flags(
        self,
        camera_id: str,
        start_ts: float,
        end_ts: float,
        *,
        has_motion: Optional[bool] = None,
        has_event: Optional[bool] = None,
    ) -> int:
        """Set motion/event flags on every committed row overlapping a range."""
        return self.mark_overlapping(
            camera_id,
            start_ts,
            end_ts,
            has_motion=has_motion,
            has_event=has_event,
        )

    def count(self, camera_id: Optional[str] = None) -> int:
        stmt = select(func.count()).select_from(recording_segment)
        if camera_id:
            stmt = stmt.where(recording_segment.c.camera_id == str(camera_id))
        with self.engine.connect() as conn:
            return int(conn.execute(stmt).scalar() or 0)

    def total_bytes(self, camera_id: Optional[str] = None) -> int:
        stmt = select(func.coalesce(func.sum(recording_segment.c.size_bytes), 0))
        if camera_id:
            stmt = stmt.where(recording_segment.c.camera_id == str(camera_id))
        with self.engine.connect() as conn:
            return int(conn.execute(stmt).scalar() or 0)

    def oldest(
        self, limit: int = 100, *, unlocked_only: bool = True
    ) -> List[Dict[str, Any]]:
        stmt = select(recording_segment)
        if unlocked_only:
            stmt = stmt.where(recording_segment.c.locked == 0)
        stmt = stmt.order_by(
            recording_segment.c.start_ts.asc(), recording_segment.c.id.asc()
        ).limit(max(1, int(limit)))
        with self.engine.connect() as conn:
            return [self._row(row) for row in conn.execute(stmt)]

    def between(
        self, camera_id: str, start_ts: float, end_ts: float
    ) -> List[Dict[str, Any]]:
        return self.segments(camera_id, start_ts, end_ts)

    def segments_page(self, after_id: int = 0, limit: int = 500) -> List[Dict[str, Any]]:
        stmt = (
            select(recording_segment)
            .where(recording_segment.c.id > int(after_id))
            .order_by(recording_segment.c.id.asc())
            .limit(max(1, int(limit)))
        )
        with self.engine.connect() as conn:
            return [self._row(row) for row in conn.execute(stmt)]

    def exists(self, segment_id: int) -> bool:
        with self.engine.connect() as conn:
            row = conn.execute(
                select(recording_segment.c.id).where(
                    and_(recording_segment.c.id == int(segment_id))
                )
            ).first()
        return row is not None


class StorageManager(threading.Thread):
    """Retention, quota, free-space and orphan reconciliation thread."""

    def __init__(
        self,
        store: RecordingStore,
        root: Path,
        config,
        *,
        bus=None,
        clock: Callable[[], float] = time.time,
        free_space_fn: Optional[Callable[[Path], Tuple[int, int, int]]] = None,
        interval_s: Optional[float] = None,
    ) -> None:
        super().__init__(name="vigil-storage", daemon=True)
        self.store = store
        self.root = Path(root)
        self._full_config = config if hasattr(config, "cameras") else None
        self.config = config.record if hasattr(config, "record") else config
        self._clock = clock
        self._free_space_fn = free_space_fn or shutil.disk_usage
        self.interval_s = max(
            0.05,
            float(
                interval_s
                if interval_s is not None
                else getattr(self.config, "cleanup_interval_s", 3600.0)
            ),
        )
        self._stop_event = threading.Event()
        self._lock = threading.Lock()
        self._bus = bus
        self._queue = bus.subscribe(4096) if bus is not None else None
        self._totals = {
            "runs": 0,
            "deleted_retention": 0,
            "deleted_quota": 0,
            "deleted_free_space": 0,
            "deleted_bytes": 0,
            "missing_files": 0,
            "orphans_registered": 0,
            "errors": 0,
            "last_run": 0.0,
        }

    def reconfigure(self, config, root: Optional[Path] = None) -> None:
        value = config.record if hasattr(config, "record") else config
        with self._lock:
            self._full_config = config if hasattr(config, "cameras") else None
            self.config = value
            if root is not None:
                self.root = Path(root)
            self.interval_s = max(
                0.05, float(getattr(value, "cleanup_interval_s", 3600.0))
            )

    def drain_events(self) -> int:
        if self._queue is None:
            return 0
        marked = 0
        while True:
            record = self._queue.get(timeout=0)
            if record is None:
                break
            camera_id = getattr(record, "camera_id", None)
            event_type = str(getattr(record, "type", "") or "")
            ts_start = getattr(record, "ts_start", None)
            if not camera_id or ts_start is None:
                continue
            ts_end = getattr(record, "ts_end", None)
            end = float(ts_end if ts_end is not None else ts_start)
            try:
                if event_type == "motion":
                    marked += self.store.mark_overlapping(
                        camera_id,
                        float(ts_start),
                        end,
                        has_motion=True,
                    )
                else:
                    marked += self.store.mark_overlapping(
                        camera_id,
                        float(ts_start),
                        end,
                        has_event=True,
                    )
            except Exception:
                log.exception(
                    "storage event flag update failed",
                    extra={"event": "storage.flag_failed"},
                )
        return marked

    def _resolve(self, stored: str) -> Optional[Path]:
        return resolve_under(self.root, stored)

    def _delete_row(self, row: Dict[str, Any]) -> Optional[int]:
        """Delete the index row and its file inside root. None means keep row."""
        path = self._resolve(str(row.get("path") or ""))
        if path is not None and path.exists():
            try:
                if path.is_symlink() or path.is_file():
                    path.unlink()
            except OSError:
                log.exception(
                    "could not delete recording segment",
                    extra={"event": "storage.delete_failed"},
                )
                return None
        try:
            self.store.delete(int(row["id"]))
        except Exception:
            log.exception("could not delete recording index row")
            return None
        return int(row.get("size_bytes") or 0)

    def _sync_orphans(self) -> Tuple[int, int]:
        missing = 0
        registered = 0
        known = set()
        after_id = 0
        while True:
            page = self.store.segments_page(after_id, 1000)
            if not page:
                break
            after_id = max(int(row["id"]) for row in page)
            for row in page:
                relative = str(row.get("path") or "")
                path = self._resolve(relative)
                if path is None or not path.is_file():
                    if self.store.delete(int(row["id"])) is not None:
                        missing += 1
                    continue
                known.add(path)
        if self.root.is_dir():
            try:
                candidates = self.root.rglob("*.mp4")
            except OSError:
                candidates = []
            for path in candidates:
                try:
                    if path.is_symlink() or not path.is_file():
                        continue
                    resolved = path.resolve()
                    resolved.relative_to(self.root.resolve())
                except (OSError, ValueError):
                    continue
                if resolved in known:
                    continue
                try:
                    relative = resolved.relative_to(self.root.resolve()).as_posix()
                    stat = resolved.stat()
                except (OSError, ValueError):
                    continue
                parts = relative.split("/")
                camera_id = parts[0] if len(parts) > 1 else "unknown"
                end = float(stat.st_mtime)
                start = max(0.0, end - max(1.0, float(self.config.segment_s)))
                self.store.add(
                    camera_id,
                    relative,
                    start,
                    end,
                    size_bytes=int(stat.st_size),
                    state="ready",
                )
                known.add(resolved)
                registered += 1
        return missing, registered

    def _retention_days(
        self,
        row: Dict[str, Any],
        now: float = 0.0,
        cache: Optional[Dict[str, Any]] = None,
    ) -> float:
        current = self.config
        full = self._full_config
        if full is not None:
            camera_id = str(row.get("camera_id") or "")
            if cache is not None and camera_id in cache:
                current = cache[camera_id]
            else:
                try:
                    camera = full.camera(camera_id)
                    current = full.record_for(camera, now)
                except Exception:
                    current = self.config
                if cache is not None:
                    cache[camera_id] = current
        if int(row.get("has_event") or 0):
            return max(
                float(getattr(current, "event_days", 0.0)),
                float(getattr(current, "detection_days", 0.0)),
                float(getattr(current, "alert_days", 0.0)),
            )
        if int(row.get("has_motion") or 0):
            return float(getattr(current, "motion_days", 0.0))
        return float(getattr(current, "continuous_days", 0.0))

    def cleanup_once(self, now: Optional[float] = None) -> Dict[str, int]:
        with self._lock:
            stamp = float(self._clock() if now is None else now)
            result = {
                "deleted_retention": 0,
                "deleted_quota": 0,
                "deleted_free_space": 0,
                "deleted_bytes": 0,
                "missing_files": 0,
                "orphans_registered": 0,
                "errors": 0,
            }
            try:
                missing, registered = self._sync_orphans()
                result["missing_files"] += missing
                result["orphans_registered"] += registered
            except Exception:
                result["errors"] += 1
                log.exception("storage orphan sync failed")

            # Retention by per-segment flags and configured days. Iterate in
            # pages so millions of 64-camera segments do not load into RAM at
            # once.
            after_id = 0
            retention_cache: Dict[str, Any] = {}
            while True:
                page = self.store.segments_page(after_id, 500)
                if not page:
                    break
                after_id = max(int(row["id"]) for row in page)
                for row in page:
                    if int(row.get("locked") or 0):
                        continue
                    days = self._retention_days(row, stamp, retention_cache)
                    if days > 0 and float(row.get("end_ts") or 0.0) >= stamp - days * 86400.0:
                        continue
                    freed = self._delete_row(row)
                    if freed is None:
                        result["errors"] += 1
                    else:
                        result["deleted_retention"] += 1
                        result["deleted_bytes"] += freed

            max_gb = float(getattr(self.config, "max_size_gb", 0.0) or 0.0)
            if max_gb > 0:
                limit = int(max_gb * GB)
                total = self.store.total_bytes()
                guard = 0
                while total > limit and guard < 1000:
                    guard += 1
                    batch = self.store.oldest(limit=100, unlocked_only=True)
                    if not batch:
                        break
                    progressed = False
                    for row in batch:
                        if total <= limit:
                            break
                        freed = self._delete_row(row)
                        if freed is None:
                            result["errors"] += 1
                            continue
                        total = max(0, total - freed)
                        progressed = True
                        result["deleted_quota"] += 1
                        result["deleted_bytes"] += freed
                    if not progressed:
                        break

            free_result = self._enforce_free_space()
            result["deleted_free_space"] += free_result.get("deleted_free_space", 0)
            result["deleted_bytes"] += free_result.get("bytes", 0)
            result["errors"] += free_result.get("errors", 0)

            self._totals["runs"] += 1
            self._totals["last_run"] = stamp
            for key in result:
                self._totals[key] += result[key]
            return result

    def _enforce_free_space(self) -> Dict[str, int]:
        result = {"deleted_free_space": 0, "bytes": 0, "errors": 0}
        min_free_gb = float(getattr(self.config, "min_free_gb", 0.0) or 0.0)
        if min_free_gb <= 0:
            return result
        self.root.mkdir(parents=True, exist_ok=True)
        try:
            _total, _used, free = self._free_space_fn(self.root)
        except OSError:
            free = 0
        needed = int(min_free_gb * GB)
        freed_total = 0
        guard = 0
        while int(free) + freed_total < needed and guard < 1000:
            guard += 1
            batch = self.store.oldest(limit=100, unlocked_only=True)
            if not batch:
                break
            progressed = False
            for row in batch:
                if int(free) + freed_total >= needed:
                    break
                freed = self._delete_row(row)
                if freed is None:
                    result["errors"] += 1
                    continue
                progressed = True
                freed_total += freed
                result["deleted_free_space"] += 1
                result["bytes"] += freed
            if not progressed:
                break
        return result

    def stats(self) -> Dict[str, Any]:
        with self._lock:
            data = dict(self._totals)
            data["interval_s"] = self.interval_s
            data["queued"] = self._queue.qsize() if self._queue is not None else 0
            data["segments"] = self.store.count()
            data["bytes"] = self.store.total_bytes()
            return data

    def run(self) -> None:
        next_cleanup = 0.0
        next_free = 0.0
        while not self._stop_event.is_set():
            try:
                self.drain_events()
                now = float(self._clock())
                if now >= next_cleanup:
                    self.cleanup_once(now=now)
                    next_cleanup = now + self.interval_s
                    next_free = now + min(self.interval_s, 30.0)
                elif (
                    float(getattr(self.config, "min_free_gb", 0.0) or 0.0) > 0
                    and now >= next_free
                ):
                    # Emergency free-space pruning runs more often than the
                    # hourly retention/index cleanup so a fast disk fill does
                    # not wait a full hour.
                    with self._lock:
                        freed = self._enforce_free_space()
                        self._totals["deleted_free_space"] += freed[
                            "deleted_free_space"
                        ]
                        self._totals["deleted_bytes"] += freed["bytes"]
                        self._totals["errors"] += freed["errors"]
                    next_free = now + min(self.interval_s, 30.0)
                wait = min(0.5, max(0.05, self.interval_s))
            except Exception:
                log.exception("storage manager loop failed")
                wait = min(1.0, max(0.05, self.interval_s))
            if self._stop_event.wait(wait):
                break
        if self._queue is not None and self._bus is not None:
            try:
                self._bus.unsubscribe(self._queue)
            except Exception:
                pass

    def stop(self, timeout: float = 5.0) -> None:
        self._stop_event.set()
        if self.is_alive() and threading.current_thread() is not self:
            self.join(timeout)
        elif self._queue is not None and self._bus is not None and not self.is_alive():
            try:
                self._bus.unsubscribe(self._queue)
            except Exception:
                pass
