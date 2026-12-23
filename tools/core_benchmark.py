"""Repeatable microbenchmarks for the hot paths changed by performance work.

Run with the project interpreter:

    python tools/core_benchmark.py
    python tools/core_benchmark.py --people 1000 --events 1500 --json

The numbers are single-machine indicators, not pass/fail thresholds. Correctness
is enforced by the pytest suite; this tool records throughput and latency.
"""

from __future__ import annotations

import argparse
import json
import os
import tempfile
import time
from pathlib import Path

import numpy as np

from vigil.analysis.backend import BackendStatus
from vigil.analysis.gallery import Gallery
from vigil.analysis.motion import MotionDetector
from vigil.analysis.pipeline import InferenceWorker, OverlayStore
from vigil.analysis.unknowns import StrangerGrouper
from vigil.config.models import FaceConfig, MotionConfig, VigilConfig
from vigil.core.bus import EventBus
from vigil.core.records import EventRecord, EventType, Frame
from vigil.storage.reader import Reader
from vigil.storage.schema import create_schema, event as event_table, make_engine
from vigil.storage.writer import DBWriterThread


class CheapBackend:
    status = BackendStatus(True, False, "fake", "benchmark")
    can_embed = True

    def __init__(self, vector: np.ndarray) -> None:
        self.vector = vector

    def detect(self, image):
        return [(20, 20, 60, 60)]

    def embed(self, image, rect):
        return self.vector


def bench_gallery(people: int, photos: int = 3, queries: int = 30) -> dict:
    rng = np.random.default_rng(1)
    gallery = Gallery()
    for person_id in range(1, people + 1):
        rows = rng.normal(size=(photos, 128)).astype(np.float32)
        gallery.add_person(person_id, rows)
    vectors = rng.normal(size=(queries, 128)).astype(np.float32)
    results = {}
    for mode in ("min", "top3_mean"):
        gallery.score(vectors[0], mode=mode)
        start = time.perf_counter()
        for vector in vectors:
            gallery.score(vector, mode=mode)
        results[mode] = round(
            (time.perf_counter() - start) / queries * 1000.0, 3
        )
    return results


def bench_pipeline(people: int = 200, frames: int = 500) -> float:
    rng = np.random.default_rng(2)
    gallery = Gallery()
    for person_id in range(1, people + 1):
        gallery.add_person(
            person_id, rng.normal(size=(3, 128)).astype(np.float32)
        )
    vector = gallery._vectors[1][0]
    config = VigilConfig()
    config.face.min_face_px_embed = 8
    worker = InferenceWorker(
        queue=None,
        config=config,
        backend=CheapBackend(vector),
        gallery=gallery,
        grouper=StrangerGrouper(),
        overlays=OverlayStore(),
        names={},
    )
    image = np.zeros((120, 120, 3), dtype=np.uint8)
    image[20:80, 20:80] = rng.integers(
        0, 255, (60, 60, 3), dtype=np.uint8
    )
    worker.process(Frame("front", 0, 0.0, 0.0, image, 120, 120))
    start = time.perf_counter()
    for index in range(1, frames + 1):
        worker.process(
            Frame("front", index, index * 0.2, index * 0.2, image, 120, 120)
        )
    return round((time.perf_counter() - start) / frames * 1000.0, 3)


def bench_motion() -> dict:
    rng = np.random.default_rng(3)
    frames = [
        rng.integers(0, 255, (360, 640, 3), dtype=np.uint8)
        for _ in range(5)
    ]
    results = {}
    for algorithm in ("mog2", "frame_diff", "running_avg"):
        detector = MotionDetector(
            MotionConfig(algorithm=algorithm), 640, 360, []
        )
        detector.update(frames[0], 0.0)
        start = time.perf_counter()
        for index in range(200):
            detector.update(frames[index % 5], index * 0.04)
        results[algorithm] = round(
            (time.perf_counter() - start) / 200.0 * 1000.0, 3
        )
    return results


def _writer_run(path: Path, count: int, dedupe: bool) -> dict:
    database = path / ("writer-%s.db" % ("dedupe" if dedupe else "plain"))
    setup_engine = make_engine(database)
    create_schema(setup_engine)
    setup_engine.dispose()
    bus = EventBus()
    writer = DBWriterThread(bus, database)
    writer.start()
    started = time.perf_counter()
    for index in range(count):
        key = "m:%d" % index if dedupe else None
        bus.publish(
            EventRecord(
                camera_id="front",
                type=EventType.MOTION,
                ts_start=float(index),
                dedupe_key=key,
            )
        )
    reader = Reader(database)
    try:
        deadline = time.monotonic() + 30.0
        while reader.count_events() < count and time.monotonic() < deadline:
            time.sleep(0.002)
        elapsed = time.perf_counter() - started
    finally:
        reader.close()
        writer.stop()
    return {
        "events": count,
        "elapsed_ms": round(elapsed * 1000.0, 1),
        "events_per_s": int(count / max(elapsed, 1e-9)),
        "batches": writer.batches,
    }


def bench_writer(events: int) -> dict:
    with tempfile.TemporaryDirectory() as temporary:
        path = Path(temporary)
        return {
            "motion_no_dedupe": _writer_run(path, events, dedupe=False),
            "dedupe_key": _writer_run(path, events, dedupe=True),
        }


def bench_reader(rows: int = 50_000) -> dict:
    with tempfile.TemporaryDirectory() as temporary:
        database = Path(temporary) / "reader.db"
        engine = create_schema(make_engine(database))
        with engine.begin() as conn:
            conn.execute(
                event_table.insert(),
                [
                    {
                        "ts_start": float(index),
                        "ts_end": float(index) + 0.5,
                        "camera_id": "front" if index % 4 else "back",
                        "type": "stranger" if index % 10 == 0 else "motion",
                        "dedupe_key": "e:%d" % index,
                    }
                    for index in range(rows)
                ],
            )
        engine.dispose()
        reader = Reader(database)
        try:
            cases = {
                "limit": {"limit": 200},
                "camera": {"limit": 200, "camera_id": "back"},
                "type": {"limit": 200, "event_type": "stranger"},
                "since": {"limit": 200, "since": 1000.0},
            }
            results = {}
            for label, kwargs in cases.items():
                started = time.perf_counter()
                for _ in range(20):
                    reader.events(**kwargs)
                results[label] = round(
                    (time.perf_counter() - started) / 20.0 * 1000.0, 3
                )
            return results
        finally:
            reader.close()


def bench_display_tile() -> dict:
    try:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication
        from vigil.core.queues import LatestFrame
        from vigil.gui.widgets.video import VideoTile
    except Exception as err:  # pragma: no cover - optional GUI extra
        return {"error": str(err)}
    application = QApplication.instance() or QApplication([])
    latest = LatestFrame()
    tile = VideoTile(latest, OverlayStore(), "front", fps=30)
    image = np.zeros((1080, 1920, 3), dtype=np.uint8)
    started = time.perf_counter()
    for index in range(50):
        now = time.monotonic()
        latest.put(
            Frame("front", index, now, now, image, 1920, 1080)
        )
        tile.refresh(now=now)
    new_frame = (time.perf_counter() - started) / 50.0 * 1000.0
    started = time.perf_counter()
    for _ in range(50):
        tile.refresh(now=now)
    same_frame = (time.perf_counter() - started) / 50.0 * 1000.0
    tile.stop()
    del application
    return {
        "new_1080p_frame_ms": round(new_frame, 3),
        "same_frame_ms": round(same_frame, 3),
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--people", type=int, default=1000)
    parser.add_argument("--events", type=int, default=1500)
    parser.add_argument("--reader-rows", type=int, default=50_000)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    payload = {
        "gallery_ms_per_query": bench_gallery(args.people),
        "pipeline_ms_per_frame": bench_pipeline(),
        "motion_ms_per_frame": bench_motion(),
        "writer": bench_writer(args.events),
        "reader_ms_per_query": bench_reader(args.reader_rows),
        "display_tile": bench_display_tile(),
    }
    if args.json:
        print(json.dumps(payload, indent=2))
        return 0
    print("Gallery score (ms/query, %d people): %s" % (args.people, payload["gallery_ms_per_query"]))
    print("Pipeline process (200 people, ms/frame): %s" % payload["pipeline_ms_per_frame"])
    print("Motion update (640x360, ms/frame): %s" % payload["motion_ms_per_frame"])
    print("Writer: %s" % payload["writer"])
    print("Reader (%d rows, ms/query): %s" % (args.reader_rows, payload["reader_ms_per_query"]))
    print("Display tile: %s" % payload["display_tile"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
