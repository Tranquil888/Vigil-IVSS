"""Synthetic multi-camera recording/analysis benchmark.

    python tools/scale_benchmark.py --cameras 2 --seconds 3 --json

Generates local synthetic MP4 sources, runs the real AppContext workers
(recording is paced from the files), and reports measured process metrics.
For RTSP scale tests use MediaMTX/FFmpeg separately and compare the JSON shape.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from vigil.config.models import CameraConfig, VigilConfig  # noqa: E402
from vigil.core.app_context import AppContext  # noqa: E402
from vigil.storage.recordings import RecordingStore  # noqa: E402
from vigil.storage.schema import make_engine  # noqa: E402
from vigil.video.source import FakeSource  # noqa: E402


def _generate_video(path: Path, width: int, height: int, fps: float, frames: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    writer = cv2.VideoWriter(
        str(path), cv2.VideoWriter_fourcc(*"mp4v"), float(fps), (int(width), int(height))
    )
    if not writer.isOpened():
        raise RuntimeError("OpenCV could not create synthetic benchmark video")
    for index in range(frames):
        frame = np.zeros((height, width, 3), dtype=np.uint8)
        frame[:, :, 0] = (index * 13) % 255
        frame[:, :, 1] = np.linspace(0, 120, width, dtype=np.uint8)[None, :]
        cv2.putText(
            frame,
            "SYNTH %04d" % index,
            (12, min(height - 12, 40)),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.7,
            (255, 255, 255),
            2,
        )
        writer.write(frame)
    writer.release()


def _video_modules() -> Dict[str, str]:
    return {
        "ffmpeg": shutil.which("ffmpeg") or "",
        "pyav": "installed" if __import__("importlib").util.find_spec("av") else "missing",
    }


def _segment_gaps(rows: List[Dict[str, Any]]) -> float:
    if len(rows) < 2:
        return 0.0
    ordered = sorted(rows, key=lambda item: float(item.get("start_ts") or 0.0))
    max_gap = 0.0
    for previous, current in zip(ordered, ordered[1:]):
        gap = float(current.get("start_ts") or 0.0) - float(
            previous.get("end_ts") or previous.get("start_ts") or 0.0
        )
        if gap > max_gap:
            max_gap = gap
    return round(max(0.0, max_gap), 3)


def run_benchmark(
    *,
    cameras: int = 2,
    seconds: float = 3.0,
    fps: float = 5.0,
    width: int = 320,
    height: int = 180,
    mode: str = "record+analysis",
    data_dir: Optional[Path] = None,
    keep_data: bool = False,
) -> Dict[str, Any]:
    if cameras < 0 or seconds <= 0 or fps <= 0:
        raise ValueError("cameras must be >= 0, seconds and fps must be > 0")
    try:
        import psutil
    except Exception:  # pragma: no cover
        psutil = None
    temp_root = None
    if data_dir is None:
        temp_root = Path(tempfile.mkdtemp(prefix="vigil-bench-"))
        root = temp_root
    else:
        root = Path(data_dir)
        root.mkdir(parents=True, exist_ok=True)
    media_dir = root / "media"
    frames = max(2, int(round((seconds + 1.5) * fps)))
    videos = []
    for index in range(cameras):
        target = media_dir / ("source-%02d.mp4" % index)
        if not target.is_file():
            _generate_video(target, width, height, fps, frames)
        videos.append(target)
    recording_enabled = mode in ("record", "record+analysis", "full")
    motion_enabled = mode in ("record+analysis", "full")
    settings = {
        "face": {"detector": "none"},
        "inference": {"analysis_fps": fps, "queue_size": 8},
        "motion": {
            "enabled": motion_enabled,
            "sample_every": 1,
            "threshold_pct": 0.5,
            "min_area_px": 50,
            "min_duration_frames": 2,
        },
        "record": {
            "enabled": recording_enabled,
            "mode": "continuous",
            "segment_s": 1.0,
            "dir": str(root / "recordings"),
            "cache_dir": str(root / "cache"),
            "min_free_gb": 0,
            "continuous_days": 3650,
            "motion_days": 3650,
            "event_days": 3650,
            "cleanup_interval_s": 3600,
        },
        "detection": {"enabled": mode == "full", "objects": ["person"]},
        "cameras": [
            {
                "id": "cam%02d" % index,
                "name": "Synthetic %02d" % index,
                "source": str(videos[index]),
                "enabled": True,
            }
            for index in range(cameras)
        ],
    }
    config = VigilConfig.model_validate(settings)
    process = psutil.Process(os.getpid()) if psutil is not None else None
    rss_before = process.memory_info().rss if process is not None else 0
    if process is not None:
        process.cpu_percent(interval=None)
    sources = {}
    started = time.time()

    def source_factory(camera):
        def frame_factory(index):
            frame = np.full((height, width, 3), 28, dtype=np.uint8)
            block = max(24, min(width, height) // 6)
            left = int((index * 11) % max(1, width - block))
            top = int((index * 7) % max(1, height - block))
            frame[top : top + block, left : left + block] = 230
            return frame

        return FakeSource(
            frame_count=0,
            width=width,
            height=height,
            read_delay=1.0 / max(1.0, fps),
            frame_factory=frame_factory,
        )

    context = AppContext(
        config,
        data_path=root / "data",
        source_factory=source_factory,
    )
    rss_samples = []
    try:
        context.start()
        sample_interval = max(0.2, min(10.0, float(seconds) / 12.0))
        deadline = started + float(seconds)
        while True:
            remaining = deadline - time.time()
            if remaining <= 0:
                break
            time.sleep(min(sample_interval, remaining))
            if process is not None:
                rss_samples.append(
                    (
                        round(time.time() - started, 3),
                        process.memory_info().rss,
                    )
                )
        cpu_percent = process.cpu_percent(interval=None) if process is not None else 0.0
        rss_after = process.memory_info().rss if process is not None else 0
        if process is not None:
            rss_samples.append(
                (round(time.time() - started, 3), process.memory_info().rss)
            )
        stats = context.stats() or {}
        record_stats = context.recordings.status()
    finally:
        context.shutdown(timeout=10.0)
        elapsed = time.time() - started
    # Read the segment index after shutdown so the final force-finalized
    # segments are included in the report.
    report_engine = make_engine(root / "data" / "vigil.db")
    try:
        rows = RecordingStore(report_engine).segments()
    finally:
        report_engine.dispose()
    record_reset = root / "recordings"
    if record_reset.exists() and recording_enabled:
        rows_after = rows
    else:
        rows_after = rows
    inference = stats.get("inference") or {}
    database = stats.get("database") or {}
    warmup_s = min(10.0, max(0.0, float(seconds) * 0.1))
    steady_rss = rss_after
    for stamp, value in rss_samples:
        if stamp >= warmup_s:
            steady_rss = value
            break
    steady_growth = (
        100.0 * (rss_after - steady_rss) / steady_rss if steady_rss else 0.0
    )
    peak_rss = max((value for _stamp, value in rss_samples), default=rss_after)
    report = {
        "generated_at": time.time(),
        "mode": mode,
        "hardware": {
            "platform": platform.platform(),
            "machine": platform.machine(),
            "cpu_count": os.cpu_count(),
            "python": sys.version.split()[0],
        },
        "versions": {"vigil": _version("vigil"), "opencv": cv2.__version__},
        "video_tools": _video_modules(),
        "config": {
            "cameras": cameras,
            "seconds": seconds,
            "fps": fps,
            "width": width,
            "height": height,
            "record_enabled": recording_enabled,
        },
        "metrics": {
            "elapsed_s": round(elapsed, 3),
            "cpu_percent": round(float(cpu_percent or 0.0), 2),
            "rss_start_mb": round(rss_before / (1024 * 1024), 2),
            "rss_end_mb": round(rss_after / (1024 * 1024), 2),
            "rss_growth_pct": round(
                (100.0 * (rss_after - rss_before) / rss_before) if rss_before else 0.0,
                2,
            ),
            "rss_warmup_s": round(warmup_s, 2),
            "rss_steady_mb": round(steady_rss / (1024 * 1024), 2),
            "rss_growth_steady_pct": round(steady_growth, 2),
            "rss_peak_mb": round(peak_rss / (1024 * 1024), 2),
            "rss_samples": len(rss_samples),
            "inference_frames": int(inference.get("frames", 0)),
            "inference_faces": int(inference.get("faces", 0)),
            "inference_dropped": int(inference.get("dropped", 0)),
            "inference_errors": int(inference.get("errors", 0)),
            "db_inserted": int(database.get("inserted", 0)),
            "recording_segments": len(rows_after),
            "recording_bytes": sum(int(row.get("size_bytes") or 0) for row in rows_after),
            "segment_max_gap_s": _segment_gaps(rows_after),
            "recording_backend": record_stats.get("mode"),
            "recording_available": record_stats.get("available"),
            "object_detector": getattr(
                getattr(context.object_detector, "status", None), "reason", ""
            ),
        },
        "notes": [
            "Synthetic local MP4 sources; recording uses the best available local backend.",
            "No claim of T1-T4 hardware tiers is implied by this run alone.",
        ],
    }
    if temp_root is not None and not keep_data:
        shutil.rmtree(str(temp_root), ignore_errors=True)
    return report


def _version(dist: str) -> str:
    try:
        import importlib.metadata

        return importlib.metadata.version(dist)
    except Exception:
        return ""


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cameras", type=int, default=2)
    parser.add_argument("--seconds", type=float, default=3.0)
    parser.add_argument("--fps", type=float, default=5.0)
    parser.add_argument("--width", type=int, default=320)
    parser.add_argument("--height", type=int, default=180)
    parser.add_argument(
        "--mode", choices=("record", "record+analysis", "full"), default="record+analysis"
    )
    parser.add_argument("--data-dir", default=None)
    parser.add_argument("--output", default=None)
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--keep-data", action="store_true")
    args = parser.parse_args(argv)
    report = run_benchmark(
        cameras=args.cameras,
        seconds=args.seconds,
        fps=args.fps,
        width=args.width,
        height=args.height,
        mode=args.mode,
        data_dir=Path(args.data_dir) if args.data_dir else None,
        keep_data=args.keep_data,
    )
    text = json.dumps(report, indent=2, default=str)
    if args.output:
        Path(args.output).parent.mkdir(parents=True, exist_ok=True)
        Path(args.output).write_text(text + "\n", encoding="utf-8")
    if args.json:
        print(text)
    else:
        print(
            "cameras=%s seconds=%s mode=%s cpu=%.1f%% rss=%.1fMB segments=%s dropped=%s"
            % (
                args.cameras,
                args.seconds,
                args.mode,
                report["metrics"]["cpu_percent"],
                report["metrics"]["rss_end_mb"],
                report["metrics"]["recording_segments"],
                report["metrics"]["inference_dropped"],
            )
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
