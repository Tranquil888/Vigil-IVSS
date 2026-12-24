"""Recording segment index. The filesystem holds video, SQLite holds the index."""

from __future__ import annotations

import time
from typing import Any, Dict, List, Optional

from sqlalchemy import and_, func, select
from sqlalchemy.engine import Engine

from .schema import recording_segment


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

    def exists(self, segment_id: int) -> bool:
        with self.engine.connect() as conn:
            row = conn.execute(
                select(recording_segment.c.id).where(
                    and_(recording_segment.c.id == int(segment_id))
                )
            ).first()
        return row is not None
