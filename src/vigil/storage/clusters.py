"""Unknown cluster review operations: merge, promote support and privacy delete."""

from __future__ import annotations

from typing import Any, Dict, List, Optional

import numpy as np
from sqlalchemy import delete, func, select, update
from sqlalchemy.engine import Engine

from .embeddings import from_blob, to_blob
from .schema import (
    event,
    snapshot,
    unknown_cluster,
)


class ClusterStore:
    def __init__(self, engine: Engine, cipher=None) -> None:
        self.engine = engine
        self.cipher = cipher

    def _decode_centroid(self, blob: bytes) -> np.ndarray:
        if self.cipher is not None:
            blob = self.cipher.decrypt(blob)
        return from_blob(blob)

    def _encode_centroid(self, vector: np.ndarray) -> bytes:
        blob = to_blob(vector)
        if self.cipher is not None:
            return self.cipher.encrypt(blob)
        return blob

    @staticmethod
    def _row(row, *, include_vector: bool = False) -> Dict[str, Any]:
        item = dict(row._mapping)
        blob = item.pop("centroid", None)
        if include_vector and blob is not None:
            item["centroid_vector"] = from_blob(blob).copy()
        return item

    def list(self, limit: int = 100, *, include_vectors: bool = False) -> List[Dict[str, Any]]:
        stmt = (
            select(unknown_cluster)
            .order_by(
                unknown_cluster.c.last_seen.desc(), unknown_cluster.c.id.desc()
            )
            .limit(max(1, min(1000, int(limit))))
        )
        with self.engine.connect() as conn:
            rows = [
                self._row(row, include_vector=include_vectors)
                for row in conn.execute(stmt)
            ]
            for item in rows:
                item["event_count"] = int(
                    conn.execute(
                        select(func.count())
                        .select_from(event)
                        .where(event.c.unknown_cluster_id == item["id"])
                    ).scalar()
                    or 0
                )
        return rows

    def get(self, cluster_id: int) -> Optional[Dict[str, Any]]:
        with self.engine.connect() as conn:
            row = conn.execute(
                select(unknown_cluster).where(
                    unknown_cluster.c.id == int(cluster_id)
                )
            ).first()
        return self._row(row) if row is not None else None

    def merge(self, source_id: int, target_id: int) -> Dict[str, Any]:
        source_id = int(source_id)
        target_id = int(target_id)
        if source_id == target_id:
            raise ValueError("cannot merge a cluster into itself")
        with self.engine.begin() as conn:
            source = conn.execute(
                select(unknown_cluster).where(
                    unknown_cluster.c.id == source_id
                )
            ).first()
            target = conn.execute(
                select(unknown_cluster).where(
                    unknown_cluster.c.id == target_id
                )
            ).first()
            if source is None or target is None:
                raise ValueError("unknown cluster does not exist")
            if source.model_id != target.model_id:
                raise ValueError("clusters use different embedding models")
            source_vec = self._decode_centroid(source.centroid).astype(np.float32)
            target_vec = self._decode_centroid(target.centroid).astype(np.float32)
            if source_vec.shape != target_vec.shape:
                raise ValueError("cluster centroid dimensions do not match")
            source_weight = max(1, int(source.n_visits or 1))
            target_weight = max(1, int(target.n_visits or 1))
            merged = (
                target_vec * float(target_weight)
                + source_vec * float(source_weight)
            ) / float(source_weight + target_weight)
            norm = float(np.linalg.norm(merged))
            if norm > 0:
                merged = merged / norm
            values = {
                "first_seen": min(
                    float(source.first_seen), float(target.first_seen)
                ),
                "last_seen": max(
                    float(source.last_seen), float(target.last_seen)
                ),
                "n_visits": int(source.n_visits or 0)
                + int(target.n_visits or 0),
                "centroid": self._encode_centroid(merged),
            }
            conn.execute(
                update(unknown_cluster)
                .where(unknown_cluster.c.id == target_id)
                .values(**values)
            )
            conn.execute(
                update(event)
                .where(event.c.unknown_cluster_id == source_id)
                .values(unknown_cluster_id=target_id)
            )
            conn.execute(
                delete(unknown_cluster).where(
                    unknown_cluster.c.id == source_id
                )
            )
            row = conn.execute(
                select(unknown_cluster).where(
                    unknown_cluster.c.id == target_id
                )
            ).first()
            return self._row(row)

    def promote(self, cluster_id: int, person_id: int) -> Dict[str, Any]:
        cluster_id = int(cluster_id)
        person_id = int(person_id)
        with self.engine.begin() as conn:
            exists = conn.execute(
                select(unknown_cluster.c.id).where(
                    unknown_cluster.c.id == cluster_id
                )
            ).first()
            if exists is None:
                raise ValueError("unknown cluster does not exist")
            result = conn.execute(
                update(event)
                .where(event.c.unknown_cluster_id == cluster_id)
                .values(
                    unknown_cluster_id=None,
                    person_id=person_id,
                    type="known_face",
                )
            )
            updated = int(result.rowcount or 0)
            conn.execute(
                delete(unknown_cluster).where(
                    unknown_cluster.c.id == cluster_id
                )
            )
        return {
            "cluster_id": cluster_id,
            "person_id": person_id,
            "events": updated,
        }

    def split(self, cluster_id: int, event_ids: List[int]) -> Dict[str, Any]:
        cluster_id = int(cluster_id)
        chosen = [int(value) for value in event_ids]
        if not chosen:
            raise ValueError("event_ids must not be empty")
        with self.engine.begin() as conn:
            source = conn.execute(
                select(unknown_cluster).where(
                    unknown_cluster.c.id == cluster_id
                )
            ).first()
            if source is None:
                raise ValueError("unknown cluster does not exist")
            rows = conn.execute(
                select(event).where(
                    event.c.unknown_cluster_id == cluster_id,
                    event.c.id.in_(chosen),
                )
            ).all()
            if len(rows) != len(set(chosen)):
                raise ValueError("some events are not in that cluster")
            first_seen = min(float(row.ts_start) for row in rows)
            last_seen = max(
                float(row.ts_end if row.ts_end is not None else row.ts_start)
                for row in rows
            )
            result = conn.execute(
                unknown_cluster.insert().values(
                    first_seen=first_seen,
                    last_seen=last_seen,
                    n_visits=len(rows),
                    centroid=source.centroid,
                    model_id=source.model_id,
                )
            )
            new_id = int(result.inserted_primary_key[0])
            conn.execute(
                update(event)
                .where(event.c.id.in_(chosen))
                .values(unknown_cluster_id=new_id)
            )
            remaining = conn.execute(
                select(func.count())
                .select_from(event)
                .where(event.c.unknown_cluster_id == cluster_id)
            ).scalar()
            if not int(remaining or 0):
                conn.execute(
                    delete(unknown_cluster).where(
                        unknown_cluster.c.id == cluster_id
                    )
                )
            else:
                conn.execute(
                    update(unknown_cluster)
                    .where(unknown_cluster.c.id == cluster_id)
                    .values(
                        n_visits=max(1, int(source.n_visits or 0) - len(rows))
                    )
                )
        return {"new_cluster_id": new_id, "events": len(rows)}

    def delete(
        self,
        cluster_id: int,
        *,
        delete_events: bool = True,
        delete_snapshots: bool = False,
    ) -> Dict[str, Any]:
        cluster_id = int(cluster_id)
        deleted_events = 0
        snapshot_paths: List[str] = []
        with self.engine.begin() as conn:
            exists = conn.execute(
                select(unknown_cluster.c.id).where(
                    unknown_cluster.c.id == cluster_id
                )
            ).first()
            if exists is None:
                return {
                    "deleted_cluster": False,
                    "deleted_events": 0,
                    "snapshot_paths": [],
                }
            if delete_events:
                events = conn.execute(
                    select(event.c.id, event.c.snapshot_id).where(
                        event.c.unknown_cluster_id == cluster_id
                    )
                ).all()
                event_ids = [int(row.id) for row in events]
                snapshot_ids = sorted(
                    {
                        int(row.snapshot_id)
                        for row in events
                        if row.snapshot_id is not None
                    }
                )
                if event_ids:
                    result = conn.execute(
                        delete(event).where(event.c.id.in_(event_ids))
                    )
                    deleted_events = int(result.rowcount or 0)
                # Remove tracklets that no longer back any event.
                conn.exec_driver_sql(
                    "DELETE FROM tracklet WHERE id NOT IN "
                    "(SELECT tracklet_id FROM event WHERE tracklet_id IS NOT NULL)"
                )
                if delete_snapshots and snapshot_ids:
                    remaining = {
                        int(row[0])
                        for row in conn.execute(
                            select(event.c.snapshot_id).where(
                                event.c.snapshot_id.in_(snapshot_ids)
                            )
                        ).all()
                    }
                    removable = [
                        sid for sid in snapshot_ids if sid not in remaining
                    ]
                    if removable:
                        snapshot_paths = [
                            str(row[0])
                            for row in conn.execute(
                                select(snapshot.c.path).where(
                                    snapshot.c.id.in_(removable)
                                )
                            ).all()
                        ]
                        conn.execute(
                            delete(snapshot).where(
                                snapshot.c.id.in_(removable)
                            )
                        )
            else:
                conn.execute(
                    update(event)
                    .where(event.c.unknown_cluster_id == cluster_id)
                    .values(unknown_cluster_id=None)
                )
            conn.execute(
                delete(unknown_cluster).where(
                    unknown_cluster.c.id == cluster_id
                )
            )
        return {
            "deleted_cluster": True,
            "deleted_events": deleted_events,
            "snapshot_paths": snapshot_paths,
        }
