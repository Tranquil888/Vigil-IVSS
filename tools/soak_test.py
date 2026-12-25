"""Run a bounded soak test and produce a pass/fail report.

    python tools/soak_test.py --cameras 2 --seconds 60 --output soak.json

Use a long --seconds (e.g. 86400) on reference hardware for release gates.
The default here is intentionally short for smoke use; reports state the
duration and criteria honestly.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))
if str(ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(ROOT / "tools"))

from scale_benchmark import run_benchmark  # noqa: E402


def evaluate(report: Dict[str, Any], *, max_growth_pct: float = 5.0, max_gap_s: float = 1.0) -> Dict[str, Any]:
    metrics = report["metrics"]
    failures = []
    if int(metrics.get("inference_errors") or 0) > 0:
        failures.append("inference errors > 0")
    if float(metrics.get("segment_max_gap_s") or 0.0) > max_gap_s:
        failures.append("recording segment gap > %.2fs" % max_gap_s)
    growth = metrics.get("rss_growth_steady_pct")
    if growth is None:
        growth = metrics.get("rss_growth_pct") or 0.0
    if abs(float(growth)) > max_growth_pct:
        failures.append(
            "steady-state RSS growth > %.1f%% (after %.1fs warmup)"
            % (max_growth_pct, float(metrics.get("rss_warmup_s") or 0.0))
        )
    report["soak"] = {
        "pass": not failures,
        "failures": failures,
        "criteria": {
            "max_growth_pct": max_growth_pct,
            "max_gap_s": max_gap_s,
            "rss_metric": "rss_growth_steady_pct"
            if "rss_growth_steady_pct" in metrics
            else "rss_growth_pct",
        },
        "duration_s": report["config"]["seconds"],
    }
    return report


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cameras", type=int, default=2)
    parser.add_argument("--seconds", type=float, default=10.0)
    parser.add_argument("--fps", type=float, default=5.0)
    parser.add_argument("--width", type=int, default=320)
    parser.add_argument("--height", type=int, default=180)
    parser.add_argument(
        "--mode", choices=("record", "record+analysis", "full"), default="record+analysis"
    )
    parser.add_argument("--data-dir", default=None)
    parser.add_argument("--output", default=None)
    parser.add_argument("--max-growth-pct", type=float, default=5.0)
    parser.add_argument("--max-gap-s", type=float, default=1.0)
    args = parser.parse_args(argv)
    report = run_benchmark(
        cameras=args.cameras,
        seconds=args.seconds,
        fps=args.fps,
        width=args.width,
        height=args.height,
        mode=args.mode,
        data_dir=Path(args.data_dir) if args.data_dir else None,
        keep_data=bool(args.data_dir),
    )
    report = evaluate(
        report,
        max_growth_pct=args.max_growth_pct,
        max_gap_s=args.max_gap_s,
    )
    text = json.dumps(report, indent=2, default=str)
    if args.output:
        Path(args.output).parent.mkdir(parents=True, exist_ok=True)
        Path(args.output).write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0 if report["soak"]["pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
