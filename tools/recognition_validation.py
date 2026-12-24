"""Validate false detections, known/unknown decisions, and stream capacity.

Run with the project interpreter:

    python tools/recognition_validation.py --backend insightface --json

The validation uses:
- synthetic non-face patterns and random background patches from sample videos;
- a gallery from ChokePoint P1E (entering) crops and a freshly composed P1L
  (leaving) video whose identities are disjoint crops from the gallery and
  whose enrolled/held-out people are split deterministically;
- unknown faces from real camera clips (identities not in the gallery);
- measured frame-processing times fed through the same bounded queue model as
  the live pipeline to estimate sustainable streams at 5 analysis FPS.
"""

from __future__ import annotations

import argparse
import heapq
import importlib.util
import json
import math
import os
import random
import sys
import tarfile
import tempfile
import time
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

if __package__ in (None, ""):
    root = Path(__file__).resolve().parents[1]
    for entry in (root, root / "src"):
        if str(entry) not in sys.path:
            sys.path.insert(0, str(entry))

import cv2  # noqa: E402
import numpy as np  # noqa: E402

from vigil.analysis.backend import create_backend  # noqa: E402
from vigil.analysis.decisions import (  # noqa: E402
    ObservationVote,
    TrackletDecision,
    decide_observation,
    decide_tracklet,
)
from vigil.analysis.gallery import Gallery  # noqa: E402
from vigil.analysis.thresholds import effective_face_config  # noqa: E402
from vigil.config.models import FaceConfig  # noqa: E402
from vigil.video.source import VIDEO_SUFFIXES  # noqa: E402

from tools.latency_harness import percentile  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


def wilson_upper(errors: int, total: int, z: float = 1.96) -> Optional[float]:
    if total <= 0:
        return None
    p = float(errors) / float(total)
    denom = 1.0 + z * z / total
    center = p + z * z / (2.0 * total)
    spread = z * math.sqrt(
        (p * (1.0 - p) + z * z / (4.0 * total)) / total
    )
    return round(min(1.0, (center + spread) / denom), 4)


def _load_chokepoint_builder():
    script = ROOT / "scripts" / "build_chokepoint.py"
    spec = importlib.util.spec_from_file_location("vigil_chokepoint_build", script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _synthetic_pattern(kind: str, size: int, rng: np.random.Generator) -> np.ndarray:
    if kind == "black":
        return np.zeros((size, size, 3), dtype=np.uint8)
    if kind == "white":
        return np.full((size, size, 3), 255, dtype=np.uint8)
    if kind == "gray":
        return np.full((size, size, 3), 127, dtype=np.uint8)
    if kind == "noise":
        return rng.integers(0, 256, (size, size, 3), dtype=np.uint8)
    if kind == "checker":
        grid = (np.indices((size, size)).sum(axis=0) // max(1, size // 16)) % 2
        gray = (grid * 220 + 18).astype(np.uint8)
        return np.repeat(gray[:, :, None], 3, axis=2)
    if kind == "gradient":
        ramp = np.linspace(0, 255, size, dtype=np.uint8)
        image = np.tile(ramp, (size, 1))
        return np.dstack([image, np.roll(image, size // 3, axis=0), 255 - image])
    if kind == "stripes":
        image = np.zeros((size, size, 3), dtype=np.uint8)
        for offset in range(0, size, max(8, size // 12)):
            image[:, offset : offset + 4] = (40, 180, 220)
        return image
    if kind == "circles":
        image = np.full((size, size, 3), 35, dtype=np.uint8)
        for _index in range(8):
            center = (
                int(rng.integers(0, size)),
                int(rng.integers(0, size)),
            )
            radius = int(rng.integers(max(3, size // 24), max(5, size // 6)))
            color = tuple(int(value) for value in rng.integers(0, 256, 3))
            cv2.circle(image, center, radius, color, -1)
        return image
    if kind == "skin_gradient":
        x = np.linspace(0, 1, size, dtype=np.float32)[None, :] + np.zeros(
            (size, 1), dtype=np.float32
        )
        y = np.linspace(0, 1, size, dtype=np.float32)[:, None] + np.zeros(
            (1, size), dtype=np.float32
        )
        tones = np.stack(
            [
                140 + 45 * x + 15 * y,
                170 + 35 * x + 10 * y,
                205 + 25 * x + 5 * y,
            ],
            axis=2,
        )
        return np.clip(tones, 0, 255).astype(np.uint8)
    raise ValueError("unknown synthetic pattern: %s" % kind)


def synthetic_non_face_patches(
    count: int = 60, seed: int = 17
) -> List[np.ndarray]:
    rng = np.random.default_rng(seed)
    kinds = (
        "black",
        "white",
        "gray",
        "noise",
        "checker",
        "gradient",
        "stripes",
        "circles",
        "skin_gradient",
    )
    sizes = (96, 128, 160, 224, 320)
    patches = []
    for index in range(max(1, int(count))):
        kind = kinds[index % len(kinds)]
        size = sizes[index % len(sizes)]
        patches.append(_synthetic_pattern(kind, size, rng))
    return patches


def _intersects(crop: Tuple[int, int, int, int], box) -> bool:
    x, y, w, h = crop
    bx, by, bw, bh = box
    return not (
        x + w <= bx or bx + bw <= x or y + h <= by or by + bh <= y
    )


def sample_background_crops(
    frames_with_boxes: Sequence[Tuple[np.ndarray, Sequence[Tuple[int, int, int, int]]]],
    count: int,
    seed: int = 23,
) -> List[np.ndarray]:
    """Pick random non-face-sized crops that avoid known face boxes."""
    rng = random.Random(seed)
    crops: List[np.ndarray] = []
    if not frames_with_boxes:
        return crops
    attempts = 0
    max_attempts = max(100, int(count) * 30)
    while len(crops) < max(1, int(count)) and attempts < max_attempts:
        attempts += 1
        frame, boxes = frames_with_boxes[rng.randrange(len(frames_with_boxes))]
        height, width = frame.shape[:2]
        side = rng.choice(
            [value for value in (96, 128, 160, 192) if value < min(height, width)]
            or [max(16, min(height, width) // 2)]
        )
        if width <= side or height <= side:
            continue
        left = rng.randint(0, max(0, width - side))
        top = rng.randint(0, max(0, height - side))
        crop_rect = (left, top, side, side)
        if any(_intersects(crop_rect, box) for box in boxes):
            continue
        crops.append(frame[top : top + side, left : left + side].copy())
    return crops


def summarize_patch_detections(
    backend, patches: Sequence[np.ndarray]
) -> Dict[str, Any]:
    false_positives = 0
    details = []
    for index, patch in enumerate(patches):
        rects = backend.detect(patch)
        if rects:
            false_positives += 1
            if len(details) < 5:
                details.append(
                    {
                        "index": index,
                        "shape": list(patch.shape[:2]),
                        "rects": [list(rect) for rect in rects],
                    }
                )
    total = len(patches)
    return {
        "patches": total,
        "false_positives": false_positives,
        "false_positive_rate": round(false_positives / total, 4) if total else None,
        "upper_95": wilson_upper(false_positives, total),
        "details": details,
    }


def summarize_classifications(rows: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    """Summarize known/unknown decision outcomes.

    Each row needs expected ("known"|"unknown"), outcome
    ("known"|"uncertain"|"unknown"), and for known predictions whether the
    predicted person id matched the expected identity.
    """
    known = [row for row in rows if row["expected"] == "known"]
    unknown = [row for row in rows if row["expected"] == "unknown"]

    known_correct = sum(
        1 for row in known if row["outcome"] == "known" and row.get("correct_id")
    )
    known_wrong = sum(
        1 for row in known if row["outcome"] == "known" and not row.get("correct_id")
    )
    known_uncertain = sum(1 for row in known if row["outcome"] == "uncertain")
    known_unknown = sum(1 for row in known if row["outcome"] == "unknown")
    unknown_known = sum(1 for row in unknown if row["outcome"] == "known")
    unknown_uncertain = sum(1 for row in unknown if row["outcome"] == "uncertain")
    unknown_unknown = sum(1 for row in unknown if row["outcome"] == "unknown")

    known_total = len(known)
    unknown_total = len(unknown)
    return {
        "known": {
            "total": known_total,
            "correct_known": known_correct,
            "correct_known_rate": (
                round(known_correct / known_total, 4) if known_total else None
            ),
            "wrong_identity_known": known_wrong,
            "wrong_identity_rate": (
                round(known_wrong / known_total, 4) if known_total else None
            ),
            "uncertain": known_uncertain,
            "uncertain_rate": (
                round(known_uncertain / known_total, 4) if known_total else None
            ),
            "as_unknown": known_unknown,
            "as_unknown_rate": (
                round(known_unknown / known_total, 4) if known_total else None
            ),
            "as_unknown_upper_95": wilson_upper(known_unknown, known_total),
            "not_known_rate": (
                round((known_uncertain + known_unknown) / known_total, 4)
                if known_total
                else None
            ),
        },
        "unknown": {
            "total": unknown_total,
            "correct_unknown": unknown_unknown,
            "correct_unknown_rate": (
                round(unknown_unknown / unknown_total, 4) if unknown_total else None
            ),
            "uncertain": unknown_uncertain,
            "uncertain_rate": (
                round(unknown_uncertain / unknown_total, 4) if unknown_total else None
            ),
            "as_known": unknown_known,
            "as_known_rate": (
                round(unknown_known / unknown_total, 4) if unknown_total else None
            ),
            "as_known_upper_95": wilson_upper(unknown_known, unknown_total),
        },
    }


def simulate_stream_capacity(
    service_ms: Sequence[float],
    streams: int,
    analysis_fps: float = 5.0,
    queue_size: int = 4,
    duration_s: float = 120.0,
) -> Dict[str, Any]:
    """Simulate one worker draining a bounded drop-oldest queue."""
    durations = [max(0.01, float(value)) for value in service_ms if value is not None]
    if not durations or streams <= 0:
        return {
            "streams": int(streams),
            "arrivals": 0,
            "dropped": 0,
            "drop_rate": None,
            "utilization": None,
            "p95_wait_ms": None,
        }
    fps = float(analysis_fps)
    steps = int(math.ceil(float(duration_s) * fps))
    events: List[Tuple[float, int, int]] = []
    events.extend(
        (
            (step + (stream + 0.5) / float(streams)) / fps,
            1,
            stream,
        )
        for step in range(steps)
        for stream in range(int(streams))
    )
    heapq.heapify(events)
    # Heap entries: (time, kind, stream, service_ms). kind 0 completes first.
    queue: List[float] = []
    dropped = 0
    arrivals = 0
    waits: List[float] = []
    busy = False
    busy_time = 0.0
    service_index = 0
    sequence = 0

    def start_service(now: float) -> None:
        nonlocal busy, busy_time, service_index, sequence
        duration = durations[service_index % len(durations)] / 1000.0
        service_index += 1
        busy = True
        busy_time += duration
        sequence += 1
        heapq.heappush(events, (now + duration, 0, -1, duration))

    while events:
        item = heapq.heappop(events)
        now = item[0]
        kind = item[1]
        if kind == 1:
            arrivals += 1
            if not busy:
                start_service(now)
            else:
                if len(queue) >= int(queue_size):
                    queue.pop(0)
                    dropped += 1
                queue.append(now)
        else:
            busy = False
            if queue:
                arrival = queue.pop(0)
                waits.append(max(0.0, (now - arrival) * 1000.0))
                start_service(now)

    return {
        "streams": int(streams),
        "arrivals": arrivals,
        "dropped": dropped,
        "drop_rate": round(dropped / float(arrivals), 5) if arrivals else None,
        "utilization": round(min(1.0, busy_time / float(duration_s)), 4),
        "p95_wait_ms": round(percentile(sorted(waits), 0.95), 2) if waits else 0.0,
    }


def stream_capacity_report(
    service_ms: Sequence[float],
    analysis_fps: float = 5.0,
    queue_size: int = 4,
    duration_s: float = 120.0,
    max_streams: int = 40,
) -> Dict[str, Any]:
    values = sorted(float(value) for value in service_ms)
    if not values:
        return {"samples": 0, "rows": []}
    rows = [
        simulate_stream_capacity(
            values,
            streams,
            analysis_fps=analysis_fps,
            queue_size=queue_size,
            duration_s=duration_s,
        )
        for streams in range(2, int(max_streams) + 1, 2)
    ]

    def highest(predicate):
        selected = [row["streams"] for row in rows if predicate(row)]
        return max(selected) if selected else 0

    mean_ms = float(np.mean(values))
    p95_ms = float(percentile(values, 0.95))
    return {
        "samples": len(values),
        "mean_ms": round(mean_ms, 2),
        "p95_ms": round(p95_ms, 2),
        "p99_ms": round(float(percentile(values, 0.99)), 2),
        "mean_capacity_streams": int(
            (1000.0 / mean_ms) // float(analysis_fps)
        ),
        "p95_capacity_streams": int((1000.0 / p95_ms) // float(analysis_fps)),
        "max_zero_drop_streams": highest(lambda row: row["dropped"] == 0),
        "max_1pct_drop_streams": highest(
            lambda row: (row["drop_rate"] or 0.0) <= 0.01
        ),
        "max_5pct_drop_streams": highest(
            lambda row: (row["drop_rate"] or 0.0) <= 0.05
        ),
        "queue_size": int(queue_size),
        "analysis_fps": float(analysis_fps),
        "duration_s": float(duration_s),
        "rows": rows,
    }


def _gather_people(gallery_dir: Path, limit: int) -> Dict[str, List[Path]]:
    groups: Dict[str, List[Path]] = {}
    root = Path(gallery_dir)
    if not root.is_dir():
        return groups
    for person_dir in sorted(path for path in root.iterdir() if path.is_dir()):
        images = sorted(
            path
            for path in person_dir.iterdir()
            if path.is_file() and path.suffix.lower() in (".jpg", ".jpeg", ".png", ".bmp", ".webp")
        )
        if limit > 0:
            images = images[:limit]
        if images:
            groups[person_dir.name] = images
    return groups


def _build_gallery(
    backend,
    gallery_dir: Path,
    limit: int,
    min_face_px: int = 24,
) -> Tuple[Dict[str, List[np.ndarray]], List[str]]:
    vectors: Dict[str, List[np.ndarray]] = defaultdict(list)
    groups = _gather_people(gallery_dir, limit)
    labels = sorted(groups)
    for label in labels:
        for path in groups[label]:
            image = cv2.imread(str(path))
            if image is None:
                continue
            rects = backend.detect(image)
            if not rects:
                continue
            largest = max(rects, key=lambda rect: int(rect[2]) * int(rect[3]))
            if min(int(largest[2]), int(largest[3])) < min_face_px:
                continue
            vector = backend.embed(image, largest)
            if vector is not None:
                vectors[label].append(np.asarray(vector, dtype=np.float32))
    return dict(vectors), labels


def _make_gallery(
    vectors: Dict[str, List[np.ndarray]], labels: Sequence[str]
) -> Tuple[Gallery, Dict[int, str], Dict[str, int]]:
    label_to_id = {label: index + 1 for index, label in enumerate(labels)}
    gallery_vectors = {
        label_to_id[label]: np.asarray(items, dtype=np.float32)
        for label, items in vectors.items()
        if label in label_to_id and items
    }
    gallery = Gallery(gallery_vectors)
    id_to_label = {value: key for key, value in label_to_id.items()}
    return gallery, id_to_label, label_to_id


def _classify_vote(
    vote: ObservationVote, expected_label: str, id_to_label: Dict[int, str]
) -> Dict[str, Any]:
    correct_id = False
    if vote.decision == "known" and vote.person_id is not None:
        correct_id = id_to_label.get(vote.person_id) == expected_label
    return {
        "outcome": vote.decision,
        "predicted": id_to_label.get(vote.person_id)
        if vote.person_id is not None
        else None,
        "correct_id": correct_id,
        "distance": vote.distance,
    }


def _classify_tracklet(
    decision: TrackletDecision, expected_label: str, id_to_label: Dict[int, str]
) -> Dict[str, Any]:
    correct_id = False
    if decision.decision == "known" and decision.person_id is not None:
        correct_id = id_to_label.get(decision.person_id) == expected_label
    return {
        "outcome": decision.decision,
        "predicted": id_to_label.get(decision.person_id)
        if decision.person_id is not None
        else None,
        "correct_id": correct_id,
        "distance": decision.score,
    }


def _build_labelled_video(
    archive: Path,
    video_path: Path,
    max_frames: int = 900,
) -> Tuple[Path, List[str]]:
    builder = _load_chokepoint_builder()
    resolved = builder.resolve_archive(archive)
    with tarfile.open(str(resolved)) as tar:
        _faces, timelines = builder.collect(tar)
        if not timelines:
            raise RuntimeError("no timelines in %s" % resolved)
        sequence = sorted(timelines)[0]
        timeline = timelines[sequence]
        lookup = {
            frame: (subject, member) for frame, subject, member in timeline
        }
        blocks = builder.contiguous_blocks(
            [item[0] for item in timeline], min_length=8
        )
        selected = []
        for block in blocks:
            selected.extend((frame, *lookup[frame]) for frame in block)
        if max_frames > 0:
            selected = selected[:max_frames]
        writer = cv2.VideoWriter(
            str(video_path),
            cv2.VideoWriter_fourcc(*"mp4v"),
            15.0,
            (640, 480),
        )
        if not writer.isOpened():
            raise RuntimeError("cannot write %s" % video_path)
        labels: List[str] = []
        try:
            for index, (_frame, subject, member) in enumerate(selected):
                face = builder.decode(tar, member)
                if face is None:
                    continue
                writer.write(builder.compose_frame(face, 640, 480, 3, index))
                labels.append(builder.label_of(sequence, subject))
        finally:
            writer.release()
    return video_path, labels


def _evaluate_video(
    backend,
    gallery: Gallery,
    id_to_label: Dict[int, str],
    video_path: Path,
    labels: Sequence[str],
    known_labels: set,
    face_config: FaceConfig,
    stride: int = 3,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], List[float], int]:
    frame_rows: List[Dict[str, Any]] = []
    tracklet_rows: List[Dict[str, Any]] = []
    service_ms: List[float] = []
    detection_misses = 0
    capture = cv2.VideoCapture(str(video_path))
    if not capture.isOpened():
        raise RuntimeError("cannot open %s" % video_path)
    try:
        index = 0
        current_label: Optional[str] = None
        current_votes: List[ObservationVote] = []
        while True:
            ok, image = capture.read()
            if not ok or image is None:
                break
            label = labels[index] if index < len(labels) else None
            index += 1
            if label is None or (index - 1) % max(1, int(stride)) != 0:
                continue
            start = time.perf_counter()
            rects = backend.detect(image)
            detect_ms = (time.perf_counter() - start) * 1000.0
            if not rects:
                detection_misses += 1
                continue
            largest = max(rects, key=lambda rect: int(rect[2]) * int(rect[3]))
            start = time.perf_counter()
            vector = backend.embed(image, largest)
            embed_ms = (time.perf_counter() - start) * 1000.0
            if vector is None:
                detection_misses += 1
                continue
            start = time.perf_counter()
            scores = gallery.score(vector, face_config.gallery_score)
            vote = decide_observation(scores, face_config)
            decision_ms = (time.perf_counter() - start) * 1000.0
            vote.weight = 1.0
            service_ms.append(detect_ms + embed_ms + decision_ms)
            expected = "known" if label in known_labels else "unknown"
            row = _classify_vote(vote, label, id_to_label)
            row["expected"] = expected
            row["label"] = label
            frame_rows.append(row)
            if current_label != label and current_label is not None:
                decision = decide_tracklet(current_votes, face_config)
                tracklet = _classify_tracklet(
                    decision, current_label, id_to_label
                )
                tracklet["expected"] = (
                    "known" if current_label in known_labels else "unknown"
                )
                tracklet["label"] = current_label
                tracklet_rows.append(tracklet)
                current_votes = []
            current_label = label
            current_votes.append(vote)
        if current_label is not None and current_votes:
            decision = decide_tracklet(current_votes, face_config)
            tracklet = _classify_tracklet(decision, current_label, id_to_label)
            tracklet["expected"] = (
                "known" if current_label in known_labels else "unknown"
            )
            tracklet["label"] = current_label
            tracklet_rows.append(tracklet)
    finally:
        capture.release()
    return frame_rows, tracklet_rows, service_ms, detection_misses


def _sample_live_frames(
    video_dir: Path, max_frames: int, stride: int
) -> List[np.ndarray]:
    if not video_dir.is_dir():
        return []
    videos = sorted(
        path
        for path in video_dir.iterdir()
        if path.is_file() and path.suffix.lower() in VIDEO_SUFFIXES
    )
    from tools.recognition_benchmark import iter_video_frames

    return [frame for _name, frame in iter_video_frames(videos, max_frames, stride)]


def run_validation(args) -> Dict[str, Any]:
    backend = create_backend(
        FaceConfig(
            detector=args.backend,
            insightface_model=args.insightface_model,
            models_dir=str(args.models),
            insightface_det_size=args.det_size,
        ),
        Path(args.models),
        device=args.device,
    )
    status = backend.status
    result: Dict[str, Any] = {
        "generated_at": time.time(),
        "backend": {
            "detector": getattr(status, "detector", "none"),
            "provider": getattr(status, "provider", ""),
            "model": getattr(status, "model", ""),
            "available": bool(getattr(status, "available", False)),
            "reason": getattr(status, "reason", ""),
        },
        "gallery": str(args.gallery),
        "analysis_fps": args.analysis_fps,
    }
    try:
        if not getattr(status, "available", False) or not getattr(
            backend, "can_embed", False
        ):
            result["error"] = getattr(status, "reason", "backend unavailable")
            return result

        # 1. Non-face false positives.
        synthetic = synthetic_non_face_patches(args.synthetic_patches)
        result["non_face_synthetic"] = summarize_patch_detections(
            backend, synthetic
        )

        live_frames = _sample_live_frames(
            Path(args.live_video_dir), args.live_frames, args.live_stride
        )
        frames_with_boxes = []
        for frame in live_frames:
            boxes = backend.detect(frame)
            frames_with_boxes.append((frame, boxes))
        unknown_service_ms: List[float] = []
        background = sample_background_crops(
            frames_with_boxes, args.background_patches
        )
        result["non_face_background"] = summarize_patch_detections(
            backend, background
        )

        # 2. Known vs unknown on a held-out ChokePoint P1L video.
        vectors, labels = _build_gallery(
            backend, Path(args.gallery), args.enroll_per_person
        )
        if not labels:
            result["error"] = "no gallery faces found in %s" % args.gallery
            return result
        known_count = int(args.known_count)
        if known_count <= 0:
            known_count = max(1, len(labels) // 2)
        known_count = max(1, min(len(labels) - 1, known_count))
        known_labels = set(labels[:known_count])
        gallery, id_to_label, _label_to_id = _make_gallery(
            vectors, sorted(known_labels)
        )
        face_config = FaceConfig(
            detector=args.backend,
            insightface_model=args.insightface_model,
            insightface_known_threshold=args.known_threshold,
            insightface_unknown_threshold=args.unknown_threshold,
            insightface_margin=args.margin,
            insightface_unknown_merge_threshold=args.merge_threshold,
            min_votes=2, min_tracklet_observations=1,
            unknown_merge_threshold=args.merge_threshold,
        )
        face_config = effective_face_config(
            face_config, getattr(backend, "model_id", "")
        )
        face_config = face_config.model_copy(
            update={
                "known_threshold": float(args.known_threshold),
                "unknown_threshold": float(args.unknown_threshold),
                "margin": float(args.margin),
                "unknown_merge_threshold": float(args.merge_threshold),
            }
        )

        with tempfile.TemporaryDirectory(prefix="vigil-validation-") as work:
            if args.test_archive:
                video, video_labels = _build_labelled_video(
                    Path(args.test_archive),
                    Path(work) / "P1L_validation.mp4",
                    max_frames=args.video_frames,
                )
            else:
                raise ValueError("--test-archive is required")
            frame_rows, tracklet_rows, service_ms, misses = _evaluate_video(
                backend,
                gallery,
                id_to_label,
                video,
                video_labels,
                known_labels,
                face_config,
                stride=args.video_stride,
            )
        result["heldout_video"] = {
            "source": str(args.test_archive),
            "people_enrolled": sorted(known_labels),
            "people_unknown": sorted(set(labels) - known_labels),
            "frames_sampled": len(frame_rows) + misses,
            "detection_misses": misses,
            "frame": summarize_classifications(frame_rows),
            "tracklet": summarize_classifications(tracklet_rows),
            "frame_rows": frame_rows[:5],
            "tracklet_rows": tracklet_rows[:5],
        }

        # 3. Unknown camera faces must not become known identities.
        if live_frames:
            all_gallery, all_id_to_label, _ = _make_gallery(vectors, labels)
            live_rows: List[Dict[str, Any]] = []
            for frame in live_frames:
                rects = backend.detect(frame)
                for rect in rects:
                    start = time.perf_counter()
                    vector = backend.embed(frame, rect)
                    elapsed = (time.perf_counter() - start) * 1000.0
                    if vector is None:
                        continue
                    scores = all_gallery.score(vector, face_config.gallery_score)
                    vote = decide_observation(scores, face_config)
                    row = _classify_vote(vote, "", all_id_to_label)
                    row["expected"] = "unknown"
                    live_rows.append(row)
                    if row["outcome"] != "unknown":
                        unknown_service_ms.append(elapsed)
            result["live_unknown_faces"] = summarize_classifications(live_rows)
        else:
            result["live_unknown_faces"] = {
                "error": "no live frames under %s" % args.live_video_dir
            }

        # 4. Multi-stream capacity from measured per-face service times.
        capacity_source = service_ms or unknown_service_ms
        result["capacity"] = {
            "source": "heldout video frames with a detected face"
            if service_ms
            else "live video face embeddings only",
            **stream_capacity_report(
                capacity_source,
                analysis_fps=args.analysis_fps,
                queue_size=args.queue_size,
                duration_s=args.duration_s,
                max_streams=args.max_streams,
            ),
        }
        return result
    finally:
        close = getattr(backend, "close", None)
        if callable(close):
            close()


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--backend",
        default="insightface",
        choices=["insightface", "dlib_cnn", "dlib_hog"],
    )
    parser.add_argument(
        "--insightface-model",
        default="buffalo_s",
        choices=["buffalo_s", "buffalo_sc", "buffalo_l"],
    )
    parser.add_argument("--models", default="models")
    parser.add_argument("--device", default="auto")
    parser.add_argument("--det-size", type=int, default=640)
    parser.add_argument("--gallery", default="data/chokepoint/faces")
    parser.add_argument(
        "--test-archive", default="test-dataset/P1L.tar"
    )
    parser.add_argument("--enroll-per-person", type=int, default=12)
    parser.add_argument(
        "--known-count",
        type=int,
        default=0,
        help="enrolled people; 0 splits the gallery in half",
    )
    parser.add_argument("--video-frames", type=int, default=900)
    parser.add_argument("--video-stride", type=int, default=3)
    parser.add_argument("--live-video-dir", default="data/live-videos")
    parser.add_argument("--live-frames", type=int, default=240)
    parser.add_argument("--live-stride", type=int, default=3)
    parser.add_argument("--synthetic-patches", type=int, default=60)
    parser.add_argument("--background-patches", type=int, default=96)
    parser.add_argument("--known-threshold", type=float, default=None)
    parser.add_argument("--unknown-threshold", type=float, default=None)
    parser.add_argument("--margin", type=float, default=None)
    parser.add_argument("--merge-threshold", type=float, default=None)
    parser.add_argument("--analysis-fps", type=float, default=5.0)
    parser.add_argument("--queue-size", type=int, default=4)
    parser.add_argument("--duration", dest="duration_s", type=float, default=120.0)
    parser.add_argument("--max-streams", type=int, default=40)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    defaults = FaceConfig(
        detector=args.backend,
        insightface_model=args.insightface_model,
    )
    if args.known_threshold is None:
        args.known_threshold = (
            defaults.insightface_known_threshold
            if args.backend == "insightface"
            else defaults.known_threshold
        )
    if args.unknown_threshold is None:
        args.unknown_threshold = (
            defaults.insightface_unknown_threshold
            if args.backend == "insightface"
            else defaults.unknown_threshold
        )
    if args.margin is None:
        args.margin = (
            defaults.insightface_margin
            if args.backend == "insightface"
            else defaults.margin
        )
    if args.merge_threshold is None:
        args.merge_threshold = (
            defaults.insightface_unknown_merge_threshold
            if args.backend == "insightface"
            else defaults.unknown_merge_threshold
        )
    try:
        report = run_validation(args)
    except (OSError, ValueError, RuntimeError, tarfile.TarError) as err:
        print("validation failed: %s" % err, file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(report, indent=2, default=str))
    else:
        backend = report.get("backend", {})
        print(
            "Recognition validation: detector=%s provider=%s model=%s"
            % (
                backend.get("detector"),
                backend.get("provider") or "n/a",
                backend.get("model") or "n/a",
            )
        )
        if report.get("error"):
            print("  error: %s" % report["error"])
            return 1
        for key, title in (
            ("non_face_synthetic", "Synthetic non-face patches"),
            ("non_face_background", "Background crops from real frames"),
        ):
            block = report.get(key, {})
            print(
                "  %-34s %d/%d false positives (%s%%), 95%% upper %.1f%%"
                % (
                    title + ":",
                    block.get("false_positives", 0),
                    block.get("patches", 0),
                    100.0 * (block.get("false_positive_rate") or 0.0),
                    100.0 * (block.get("upper_95") or 0.0),
                )
            )
        video = report.get("heldout_video", {})
        for level in ("frame", "tracklet"):
            summary = video.get(level, {})
            known = summary.get("known", {})
            unknown = summary.get("unknown", {})
            print(
                "  held-out P1L %-8s known %d: %d correct (%s%%), %d wrong id, "
                "%d uncertain, %d as unknown; unknown %d: %d as known (%s%%), "
                "%d uncertain, %d correct"
                % (
                    level,
                    known.get("total", 0),
                    known.get("correct_known", 0),
                    100.0 * (known.get("correct_known_rate") or 0.0),
                    known.get("wrong_identity_known", 0),
                    known.get("uncertain", 0),
                    known.get("as_unknown", 0),
                    unknown.get("total", 0),
                    unknown.get("as_known", 0),
                    100.0 * (unknown.get("as_known_rate") or 0.0),
                    unknown.get("uncertain", 0),
                    unknown.get("correct_unknown", 0),
                )
            )
        live = report.get("live_unknown_faces", {})
        if "unknown" in live:
            unknown = live["unknown"]
            print(
                "  real-video unknown faces %d: %d as known (%s%%), %d uncertain, "
                "%d correct"
                % (
                    unknown.get("total", 0),
                    unknown.get("as_known", 0),
                    100.0 * (unknown.get("as_known_rate") or 0.0),
                    unknown.get("uncertain", 0),
                    unknown.get("correct_unknown", 0),
                )
            )
        capacity = report.get("capacity", {})
        print(
            "  capacity: mean %.2f ms / p95 %.2f ms -> p95 %.1f fps, "
            "zero-drop %d streams, <=1%% drop %d, <=5%% drop %d at %.1f fps "
            "(queue %d)"
            % (
                capacity.get("mean_ms", 0.0),
                capacity.get("p95_ms", 0.0),
                1000.0 / capacity.get("p95_ms", 1.0),
                capacity.get("max_zero_drop_streams", 0),
                capacity.get("max_1pct_drop_streams", 0),
                capacity.get("max_5pct_drop_streams", 0),
                args.analysis_fps,
                args.queue_size,
            )
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
