"""In-memory embedding gallery. One score per enrolled person."""

from __future__ import annotations

import threading
from dataclasses import dataclass
from typing import Dict, List, Optional

import numpy as np


@dataclass
class PersonScore:
    person_id: int
    distance: float
    threshold: Optional[float] = None


def _normalize(vector: np.ndarray) -> np.ndarray:
    vector = np.asarray(vector, dtype=np.float32).reshape(-1)
    norm = float(np.linalg.norm(vector))
    if norm <= 0:
        return vector
    return vector / norm


class Gallery:
    """Person vectors, safe to rebuild from the GUI while inference scores."""

    def __init__(
        self,
        vectors: Optional[Dict[int, np.ndarray]] = None,
        thresholds: Optional[Dict[int, float]] = None,
    ) -> None:
        self._lock = threading.RLock()
        self._vectors: Dict[int, np.ndarray] = {}
        self._thresholds: Dict[int, float] = {}
        self._cache = None
        if vectors:
            self.replace(vectors, thresholds=thresholds)
        elif thresholds:
            self.set_thresholds(thresholds)

    def add(self, person_id: int, vector: np.ndarray) -> None:
        self.add_person(person_id, np.atleast_2d(np.asarray(vector)))

    def add_person(self, person_id: int, vectors: np.ndarray) -> None:
        rows = self._prepare(vectors)
        with self._lock:
            existing = self._vectors.get(person_id)
            if existing is None:
                self._vectors[person_id] = rows
            else:
                self._vectors[person_id] = np.vstack([existing, rows])
            self._cache = None

    @staticmethod
    def _prepare(vectors: np.ndarray) -> np.ndarray:
        rows = np.atleast_2d(np.asarray(vectors, dtype=np.float32))
        return np.vstack([_normalize(row) for row in rows])

    def replace(
        self,
        vectors: Dict[int, np.ndarray],
        thresholds: Optional[Dict[int, float]] = None,
    ) -> None:
        """Swap the whole gallery in one step, so readers never see it half built."""
        built = {
            int(person_id): self._prepare(rows)
            for person_id, rows in (vectors or {}).items()
        }
        cleaned = {
            int(person_id): float(value)
            for person_id, value in (thresholds or {}).items()
            if value is not None
        }
        with self._lock:
            self._vectors = built
            self._thresholds = cleaned
            self._cache = None

    def set_thresholds(self, thresholds: Optional[Dict[int, float]]) -> None:
        cleaned = {
            int(person_id): float(value)
            for person_id, value in (thresholds or {}).items()
            if value is not None
        }
        with self._lock:
            self._thresholds = cleaned

    def remove_person(self, person_id: int) -> None:
        with self._lock:
            self._vectors.pop(person_id, None)
            self._cache = None

    def clear(self) -> None:
        with self._lock:
            self._vectors.clear()
            self._cache = None

    def person_ids(self) -> List[int]:
        with self._lock:
            return sorted(self._vectors)

    def _score_cache(self):
        with self._lock:
            if self._cache is not None:
                return self._cache
            if not self._vectors:
                return None
            person_ids: List[int] = []
            starts: List[int] = []
            counts: List[int] = []
            blocks: List[np.ndarray] = []
            offset = 0
            for person_id, rows in self._vectors.items():
                person_ids.append(int(person_id))
                starts.append(offset)
                counts.append(int(rows.shape[0]))
                blocks.append(rows)
                offset += int(rows.shape[0])
            matrix = np.ascontiguousarray(np.vstack(blocks), dtype=np.float32)
            norms = np.einsum("ij,ij->i", matrix, matrix)
            groups = np.repeat(
                np.arange(len(person_ids), dtype=np.intp),
                np.asarray(counts, dtype=np.intp),
            )
            self._cache = (
                matrix,
                np.asarray(norms, dtype=np.float32),
                np.asarray(starts, dtype=np.intp),
                np.asarray(counts, dtype=np.intp),
                groups,
                person_ids,
            )
            return self._cache

    def score(self, vector: np.ndarray, mode: str = "min") -> List[PersonScore]:
        cache = self._score_cache()
        if cache is None:
            return []
        with self._lock:
            cached = self._cache
            if cached is not None:
                cache = cached
            thresholds = dict(self._thresholds)
        matrix, norms, starts, counts, groups, person_ids = cache
        query = _normalize(vector)
        if query.size != matrix.shape[1]:
            raise ValueError(
                "embedding dimension %d does not match gallery dimension %d"
                % (query.size, matrix.shape[1])
            )
        query_norm = float(np.dot(query, query))
        distances = np.sqrt(
            np.maximum(0.0, norms + query_norm - 2.0 * (matrix @ query))
        )
        if mode == "top3_mean":
            order = np.lexsort((distances, groups))
            ordered = distances[order]
            take = np.minimum(counts, 3)
            sums = np.zeros(len(counts), dtype=np.float64)
            last = max(0, int(ordered.shape[0]) - 1)
            for offset in range(3):
                indices = np.minimum(starts + offset, last)
                sums += np.where(counts > offset, ordered[indices], 0.0)
            reduced = (sums / np.maximum(1, take)).tolist()
        else:
            reduced = [
                float(value) for value in np.minimum.reduceat(distances, starts)
            ]
        scores = [
            PersonScore(
                person_id=person_id,
                distance=distance,
                threshold=thresholds.get(person_id),
            )
            for person_id, distance in zip(person_ids, reduced)
        ]
        scores.sort(key=lambda item: item.distance)
        return scores
