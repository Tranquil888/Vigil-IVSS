"""Benchmark face recognition backends on real video frames.

    python tools/recognition_benchmark.py --backend all --json

Collects seeded frames from the configured video directory, runs detection and
embedding through the same backend classes the app uses, and reports latency,
memory, and a conservative multi-stream capacity estimate. This tool is a
measurement aid; correctness is enforced by pytest.
"""

from __future__ import annotations

import argparse
import gc
import json
import os
import platform
import subprocess
import sys
import time
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

if __package__ in (None, ""):
    root = Path(__file__).resolve().parents[1]
    for entry in (root, root / "src"):
        if str(entry) not in sys.path:
            sys.path.insert(0, str(entry))

import cv2  # noqa: E402
import numpy as np  # noqa: E402
import psutil  # noqa: E402

from vigil.analysis.backend import create_backend  # noqa: E402
from vigil.config.models import FaceConfig  # noqa: E402
from vigil.video.source import VIDEO_SUFFIXES  # noqa: E402

from tools.latency_harness import percentile  # noqa: E402


def backend_names(choice: str) -> List[str]:
    value = str(choice).strip().lower()
    if value == "all":
        return ["dlib_cnn", "insightface"]
    return [value]


def resolve_videos(video_dir: str, limit: int = 4) -> List[Path]:
    root = Path(video_dir)
    if not root.is_dir():
        raise ValueError("video directory not found: %s" % root)
    found = sorted(
        path
        for path in root.iterdir()
        if path.is_file() and path.suffix.lower() in VIDEO_SUFFIXES
    )
    if not found:
        raise ValueError("no video files in %s" % root)
    return found[: max(1, int(limit))]


def build_face_config(
    detector: str,
    models_dir: Path,
    insightface_model: str = "buffalo_s",
    det_size: int = 640,
) -> FaceConfig:
    return FaceConfig(
        detector=detector,
        models_dir=str(models_dir),
        insightface_model=insightface_model,
        insightface_det_size=int(det_size),
    )


def summarize_latency(samples: Sequence[float]) -> Dict[str, Optional[float]]:
    values = [float(value) for value in samples]
    if not values:
        return {"n": 0, "mean": None, "p50": None, "p95": None, "p99": None, "max": None}
    ordered = sorted(values)
    return {
        "n": len(values),
        "mean": round(float(np.mean(values)), 2),
        "p50": round(percentile(ordered, 0.50), 2),
        "p95": round(percentile(ordered, 0.95), 2),
        "p99": round(percentile(ordered, 0.99), 2),
        "max": round(max(values), 2),
    }


def stream_capacity(
    frame_ms: Optional[float], analysis_fps: float = 5.0
) -> Dict[str, Optional[float]]:
    if frame_ms is None or frame_ms <= 0:
        return {
            "seconds_per_frame": None,
            "frames_per_second": None,
            "streams_at_analysis_fps": 0,
        }
    frame_s = float(frame_ms) / 1000.0
    fps = 1.0 / frame_s
    return {
        "seconds_per_frame": round(frame_s, 4),
        "frames_per_second": round(fps, 1),
        "streams_at_analysis_fps": int(fps // float(analysis_fps)),
    }


def gpu_memory_mb() -> Optional[float]:
    executable = "nvidia-smi"
    try:
        result = subprocess.run(
            [
                executable,
                "--query-gpu=memory.used",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True,
            text=True,
            timeout=3,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode != 0 or not result.stdout.strip():
        return None
    try:
        first = result.stdout.strip().splitlines()[0]
        return float(first.strip())
    except (TypeError, ValueError):
        return None


def rss_mb() -> float:
    return float(psutil.Process(os.getpid()).memory_info().rss) / (1024.0 * 1024.0)


def iter_video_frames(
    paths: Sequence[Path], max_frames: int, stride: int
) -> List[Tuple[str, np.ndarray]]:
    """Read frames spread across every video's duration.

    Quotas are redistributed when a short clip cannot fill its share, and
    positions are spread across the clip instead of always starting at frame 0.
    """
    frames: List[Tuple[str, np.ndarray]] = []
    stride = max(1, int(stride))
    limit = max(1, int(max_frames))
    infos = []
    for path in list(paths):
        capture = cv2.VideoCapture(str(path))
        total = 0
        if capture.isOpened():
            total = int(capture.get(cv2.CAP_PROP_FRAME_COUNT)) or 0
        capture.release()
        capacity = (
            max(1, ((total - 1) // stride) + 1) if total > 0 else limit
        )
        infos.append((path, total, capacity))
    if not infos:
        return frames

    quotas = [0] * len(infos)
    remaining = limit
    while remaining > 0:
        progressed = False
        for index, (_path, _total, capacity) in enumerate(infos):
            if remaining <= 0:
                break
            if quotas[index] < capacity:
                quotas[index] += 1
                remaining -= 1
                progressed = True
        if not progressed:
            break

    for (path, total, _capacity), quota in zip(infos, quotas):
        if quota <= 0:
            continue
        capture = cv2.VideoCapture(str(path))
        if not capture.isOpened():
            capture.release()
            continue
        try:
            if total > 0:
                positions = list(range(0, total, stride))
                if not positions:
                    positions = [0]
                if len(positions) > quota:
                    chosen = []
                    for offset in range(quota):
                        position_index = min(
                            len(positions) - 1,
                            int((offset + 0.5) * len(positions) / quota),
                        )
                        chosen.append(positions[position_index])
                else:
                    chosen = positions
                for position in chosen:
                    capture.set(cv2.CAP_PROP_POS_FRAMES, int(position))
                    ok, image = capture.read()
                    if ok:
                        frames.append((path.name, image))
            else:
                taken = 0
                index = 0
                while taken < quota:
                    ok, image = capture.read()
                    if not ok:
                        break
                    if index % stride == 0:
                        frames.append((path.name, image))
                        taken += 1
                    index += 1
        finally:
            capture.release()
    return frames


def benchmark_backend(
    detector: str,
    frames: Sequence[Tuple[str, np.ndarray]],
    models_dir: Path,
    insightface_model: str = "buffalo_s",
    device: str = "auto",
    det_size: int = 640,
    analysis_fps: float = 5.0,
) -> dict:
    if not frames:
        raise ValueError("no frames to benchmark")
    face = build_face_config(detector, models_dir, insightface_model, det_size)
    rss_before = rss_mb()
    gpu_before = gpu_memory_mb()
    started = time.perf_counter()
    backend = create_backend(face, Path(models_dir), device=device)
    init_s = time.perf_counter() - started
    status = backend.status
    result: Dict[str, object] = {
        "backend": detector,
        "requested_model": insightface_model,
        "status": {
            "available": bool(getattr(status, "available", False)),
            "provider": getattr(status, "provider", ""),
            "model": getattr(status, "model", ""),
            "model_id": getattr(backend, "model_id", ""),
            "cuda": bool(getattr(status, "cuda", False)),
            "reason": getattr(status, "reason", ""),
        },
        "init_s": round(init_s, 3),
        "can_embed": bool(getattr(backend, "can_embed", False)),
        "rss_before_mb": round(rss_before, 1),
        "rss_after_init_mb": round(rss_mb(), 1),
        "gpu_before_mb": gpu_before,
        "gpu_after_init_mb": gpu_memory_mb(),
    }
    if not getattr(status, "available", False):
        close = getattr(backend, "close", None)
        if callable(close):
            close()
        del backend
        gc.collect()
        result["error"] = getattr(status, "reason", "backend unavailable")
        return result

    can_embed = bool(getattr(backend, "can_embed", False))
    detect_ms: List[float] = []
    embed_ms: List[float] = []
    frame_ms: List[float] = []
    faces_per_frame: List[int] = []
    frames_with_faces = 0
    frames_with_detections = 0
    detected_boxes = 0
    for _source, image in frames:
        detect_start = time.perf_counter()
        rects = backend.detect(image)
        detect_elapsed = (time.perf_counter() - detect_start) * 1000.0
        detect_ms.append(detect_elapsed)
        total = detect_elapsed
        count = 0
        if rects:
            detected_boxes += len(rects)
            frames_with_detections += 1
        for rect in (rects if can_embed else []):
            embed_start = time.perf_counter()
            vector = backend.embed(image, rect)
            embedding_elapsed = (time.perf_counter() - embed_start) * 1000.0
            if vector is not None:
                embed_ms.append(embedding_elapsed)
                total += embedding_elapsed
                count += 1
        faces_per_frame.append(count)
        if count:
            frames_with_faces += 1
        frame_ms.append(total)
    result["can_embed"] = can_embed

    gpu_after = gpu_memory_mb()
    result["gpu_after_mb"] = gpu_after
    result["frames"] = len(frame_ms)
    result["frames_with_faces"] = frames_with_faces
    result["frames_with_detections"] = frames_with_detections
    result["detected_boxes"] = detected_boxes
    result["faces"] = sum(faces_per_frame)
    result["embedding_calls"] = len(embed_ms)
    result["detection_only"] = not can_embed or len(embed_ms) == 0
    result["faces_per_frame"] = {
        "mean": round(float(np.mean(faces_per_frame)), 2),
        "max": int(max(faces_per_frame)),
    }
    result["detect_ms"] = summarize_latency(detect_ms)
    result["embed_ms"] = summarize_latency(embed_ms)
    result["frame_ms"] = summarize_latency(frame_ms)
    result["capacity_mean"] = stream_capacity(
        result["frame_ms"]["mean"], analysis_fps
    )
    result["capacity_p95"] = stream_capacity(
        result["frame_ms"]["p95"], analysis_fps
    )
    result["analyzed_fps_target"] = float(analysis_fps)
    close = getattr(backend, "close", None)
    if callable(close):
        close()
    del backend
    gc.collect()
    result["rss_after_close_mb"] = round(rss_mb(), 1)
    return result


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--backend",
        default="all",
        choices=["all", "dlib_cnn", "dlib_hog", "insightface"],
        help="backend(s) to measure",
    )
    parser.add_argument(
        "--insightface-model",
        default="buffalo_s",
        choices=["buffalo_s", "buffalo_sc", "buffalo_l"],
    )
    parser.add_argument("--video-dir", default="data/live-videos")
    parser.add_argument("--max-videos", type=int, default=4)
    parser.add_argument("--frames", type=int, default=60)
    parser.add_argument(
        "--stride",
        type=int,
        default=10,
        help="read every Nth video frame",
    )
    parser.add_argument("--models", default="models")
    parser.add_argument("--device", default="auto")
    parser.add_argument("--det-size", type=int, default=640)
    parser.add_argument("--analysis-fps", type=float, default=5.0)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    try:
        videos = resolve_videos(args.video_dir, args.max_videos)
        frames = iter_video_frames(
            videos, max(1, int(args.frames)), max(1, int(args.stride))
        )
    except ValueError as err:
        print(str(err), file=sys.stderr)
        return 2
    if not frames:
        print("no readable frames found in %s" % args.video_dir, file=sys.stderr)
        return 2

    results = []
    for detector in backend_names(args.backend):
        try:
            result = benchmark_backend(
                detector,
                frames,
                Path(args.models),
                insightface_model=args.insightface_model,
                device=args.device,
                det_size=args.det_size,
                analysis_fps=args.analysis_fps,
            )
        except Exception as err:
            result = {
                "backend": detector,
                "error": "%s: %s" % (type(err).__name__, err),
            }
        results.append(result)

    payload = {
        "generated_at": time.time(),
        "platform": platform.platform(),
        "python": sys.version.split()[0],
        "videos": [path.name for path in videos],
        "sampled": {
            "frames": len(frames),
            "stride": int(args.stride),
            "video_count": len(videos),
        },
        "results": results,
    }
    if args.json:
        print(json.dumps(payload, indent=2))
    else:
        print(
            "Recognition benchmark: %d frames from %d videos (stride %d)"
            % (len(frames), len(videos), args.stride)
        )
        for result in results:
            print("")
            if "error" in result:
                print("%s: ERROR %s" % (result["backend"], result["error"]))
                continue
            status = result["status"]
            print(
                "%s: provider=%s model=%s init=%.2fs"
                % (
                    result["backend"],
                    status.get("provider") or "unknown",
                    status.get("model") or status.get("model_id") or "dlib",
                    result["init_s"],
                )
            )
            print(
                "  rss %.1f -> %.1f MB, gpu %s -> %s MB"
                % (
                    result["rss_before_mb"],
                    result["rss_after_init_mb"],
                    result["gpu_before_mb"],
                    result["gpu_after_mb"],
                )
            )
            print(
                "  frames=%d with_faces=%d faces=%d embeds=%d (%.2f/frame)%s"
                % (
                    result["frames"],
                    result["frames_with_faces"],
                    result["faces"],
                    result["embedding_calls"],
                    result["faces_per_frame"]["mean"],
                    " [detection-only]"
                    if result.get("detection_only")
                    else "",
                )
            )
            for label in ("detect_ms", "embed_ms", "frame_ms"):
                stats = result[label]
                if stats["n"] == 0:
                    print("  %-9s n=0" % label)
                    continue
                print(
                    "  %-9s n=%d mean=%.2f p50=%.2f p95=%.2f p99=%.2f max=%.2f ms"
                    % (
                        label,
                        stats["n"],
                        stats["mean"],
                        stats["p50"],
                        stats["p95"],
                        stats["p99"],
                        stats["max"],
                    )
                )
            print(
                "  capacity  p95 %.1f fps -> %d stream(s) at %.1f fps; "
                "mean %.1f fps -> %d stream(s)"
                % (
                    result["capacity_p95"]["frames_per_second"] or 0.0,
                    result["capacity_p95"]["streams_at_analysis_fps"],
                    result["analyzed_fps_target"],
                    result["capacity_mean"]["frames_per_second"] or 0.0,
                    result["capacity_mean"]["streams_at_analysis_fps"],
                )
            )

    return 0 if any("error" not in result for result in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
