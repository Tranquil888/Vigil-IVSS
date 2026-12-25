"""Person/object detector accuracy and latency benchmark on COCO-style data.

    python tools/object_benchmark.py --images DIR --labels annotations.json \
        --model models/nanodet_plus_m_1_5x_416.onnx --threshold 0.5 --json

Prints a deterministic JSON report. Uses held-out images; an evaluation run is
not a certification unless the dataset provenance and commands are recorded.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from vigil.analysis.objects import ObjectDetection  # noqa: E402

Rect = Tuple[int, int, int, int]


def _iou(first: Sequence[float], second: Sequence[float]) -> float:
    ax, ay, aw, ah = [float(value) for value in first[:4]]
    bx, by, bw, bh = [float(value) for value in second[:4]]
    left = max(ax, bx)
    top = max(ay, by)
    right = min(ax + aw, bx + bw)
    bottom = min(ay + ah, by + bh)
    overlap = max(0.0, right - left) * max(0.0, bottom - top)
    if overlap <= 0:
        return 0.0
    union = aw * ah + bw * bh - overlap
    return overlap / union if union > 0 else 0.0


def match_predictions(
    predictions: Sequence[Sequence[float]],
    ground_truth: Sequence[Sequence[float]],
    iou_threshold: float = 0.5,
) -> Tuple[int, int, int]:
    """Greedy IoU matching: returns (tp, fp, fn)."""
    gt = [list(item[:4]) for item in ground_truth]
    matched = set()
    tp = 0
    fp = 0
    for prediction in predictions:
        best_index = None
        best_overlap = -1.0
        for index, target in enumerate(gt):
            if index in matched:
                continue
            overlap = _iou(prediction, target)
            if overlap > best_overlap:
                best_overlap = overlap
                best_index = index
        if best_index is not None and best_overlap >= iou_threshold:
            matched.add(best_index)
            tp += 1
        else:
            fp += 1
    fn = len(gt) - len(matched)
    return tp, fp, fn


def percentile(values: Sequence[float], ratio: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(float(item) for item in values)
    index = min(len(ordered) - 1, max(0, int(round((len(ordered) - 1) * ratio))))
    return ordered[index]


def evaluate_detector(
    detector: Any,
    samples: Sequence[Dict[str, Any]],
    *,
    threshold: float = 0.5,
    iou_threshold: float = 0.5,
) -> Dict[str, Any]:
    """Evaluate a detector on samples: each has image, gt_person, negatives."""
    latencies: List[float] = []
    tp = fp = fn = 0
    false_positive_images = 0
    per_class: Dict[str, int] = {}
    total_gt = 0
    per_sample = []
    for sample in samples:
        image = sample["image"]
        gt = list(sample.get("gt_person") or [])
        started = time.perf_counter()
        detections = list(detector.detect(image) or [])
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        latencies.append(elapsed_ms)
        filtered = [
            item
            for item in detections
            if float(getattr(item, "score", 0.0)) >= float(threshold)
        ]
        for item in filtered:
            label = str(getattr(item, "label", "") or "").lower()
            per_class[label] = per_class.get(label, 0) + 1
        person = [
            list(item.rect)
            for item in filtered
            if str(getattr(item, "label", "")).lower() == "person"
        ]
        sample_tp, sample_fp, sample_fn = match_predictions(
            person, gt, iou_threshold
        )
        if not gt and person:
            false_positive_images += 1
        tp += sample_tp
        fp += sample_fp
        fn += sample_fn
        total_gt += len(gt)
        per_sample.append(
            {
                "name": sample.get("name", ""),
                "ground_truth": len(gt),
                "predictions": len(person),
                "tp": sample_tp,
                "fp": sample_fp,
                "fn": sample_fn,
                "latency_ms": round(elapsed_ms, 3),
            }
        )
    precision = tp / float(tp + fp) if (tp + fp) else 1.0 if total_gt == 0 else 0.0
    recall = tp / float(tp + fn) if (tp + fn) else 1.0
    status = getattr(detector, "status", None)
    return {
        "threshold": float(threshold),
        "iou_threshold": float(iou_threshold),
        "images": len(samples),
        "ground_truth_person": total_gt,
        "true_positives": tp,
        "false_positives": fp,
        "false_negatives": fn,
        "precision": round(precision, 4),
        "recall": round(recall, 4),
        "false_positive_images": false_positive_images,
        "per_class": dict(sorted(per_class.items())),
        "latency_ms": {
            "p50": round(percentile(latencies, 0.50), 3),
            "p95": round(percentile(latencies, 0.95), 3),
            "mean": round(sum(latencies) / len(latencies), 3) if latencies else 0.0,
        },
        "provider": getattr(status, "provider", ""),
        "device": getattr(status, "provider", "cpu") or "cpu",
        "model": getattr(status, "model", ""),
        "per_image": per_sample,
    }


def _image_path(images_dir: Path, file_name: str) -> Optional[Path]:
    candidate = images_dir / file_name
    if candidate.is_file():
        return candidate
    by_name = images_dir / Path(file_name).name
    if by_name.is_file():
        return by_name
    matches = list(images_dir.rglob(Path(file_name).name))
    return matches[0] if matches else None


def load_coco_samples(
    images_dir: Path, labels_path: Path
) -> List[Dict[str, Any]]:
    data = json.loads(Path(labels_path).read_text(encoding="utf-8"))
    categories = {
        int(item["id"]): str(item.get("name") or "").lower()
        for item in data.get("categories", [])
    }
    annotations: Dict[int, List[List[float]]] = {}
    for item in data.get("annotations", []):
        if int(item.get("iscrowd") or 0):
            continue
        category = categories.get(int(item.get("category_id") or 0), "")
        if category != "person":
            continue
        annotations.setdefault(int(item.get("image_id") or 0), []).append(
            [float(value) for value in item.get("bbox", [0, 0, 0, 0])]
        )
    samples = []
    for item in data.get("images", []):
        path = _image_path(Path(images_dir), str(item.get("file_name") or ""))
        if path is None:
            continue
        image = cv2.imread(str(path))
        if image is None:
            continue
        samples.append(
            {
                "name": str(item.get("file_name") or path.name),
                "image": image,
                "gt_person": annotations.get(int(item.get("id") or 0), []),
            }
        )
    return samples


def run_benchmark(
    images_dir: Path,
    labels_path: Path,
    *,
    model_path: Optional[Path] = None,
    detector: Any = None,
    threshold: float = 0.5,
    iou_threshold: float = 0.5,
    provider: str = "auto",
) -> Dict[str, Any]:
    samples = load_coco_samples(Path(images_dir), Path(labels_path))
    if not samples:
        raise ValueError("no annotated images were found")
    if detector is None:
        from vigil.analysis.objects import ObjectDetector
        from vigil.config.models import DetectionConfig

        config = DetectionConfig(
            enabled=True,
            min_score=float(threshold),
            objects=["person"],
        )
        if model_path is None or not Path(model_path).is_file():
            raise ValueError("a readable --model ONNX path is required")
        detector = ObjectDetector(config, Path(model_path), provider=provider)
        if not getattr(detector, "available", False):
            reason = getattr(getattr(detector, "status", None), "reason", "unavailable")
            raise RuntimeError("object detector unavailable: %s" % reason)
    report = evaluate_detector(
        detector,
        samples,
        threshold=threshold,
        iou_threshold=iou_threshold,
    )
    report["images_dir"] = str(images_dir)
    report["labels"] = str(labels_path)
    return report


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--images", required=True)
    parser.add_argument("--labels", required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--threshold", type=float, default=0.5)
    parser.add_argument("--iou", type=float, default=0.5)
    parser.add_argument("--provider", default="auto")
    parser.add_argument("--output", default=None)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    try:
        report = run_benchmark(
            Path(args.images),
            Path(args.labels),
            model_path=Path(args.model),
            threshold=args.threshold,
            iou_threshold=args.iou,
            provider=args.provider,
        )
    except Exception as err:
        print("Vigil: %s" % err, file=sys.stderr)
        return 2
    text = json.dumps(report, indent=2, default=str)
    if args.output:
        Path(args.output).parent.mkdir(parents=True, exist_ok=True)
        Path(args.output).write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
