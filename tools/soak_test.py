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
from typing import Any, Dict, Optional

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))
if str(ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(ROOT / "tools"))

from scale_benchmark import run_benchmark  # noqa: E402


CERTIFICATION_MIN_SECONDS = {
    "T1": 3600.0,
    "T2": 3600.0,
    "T3": 86400.0,
    "T4": 86400.0,
}


def evaluate(
    report: Dict[str, Any],
    *,
    max_growth_pct: float = 5.0,
    max_gap_s: float = 1.0,
    tier: Optional[str] = None,
) -> Dict[str, Any]:
    metrics = report["metrics"]
    failures = []
    tier_value = str(tier).upper() if tier else None
    if tier_value and tier_value not in CERTIFICATION_MIN_SECONDS:
        failures.append("unknown certification tier %s" % tier_value)
    duration_s = float(report["config"].get("seconds") or 0.0)
    if tier_value in CERTIFICATION_MIN_SECONDS:
        required = CERTIFICATION_MIN_SECONDS[tier_value]
        if duration_s < required:
            failures.append(
                "%s certification requires at least %.0fs (run was %.0fs)"
                % (tier_value, required, duration_s)
            )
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
        "tier": tier_value,
        "certification_requested": bool(tier_value),
        "certified": bool(
            tier_value
            and not failures
            and duration_s >= CERTIFICATION_MIN_SECONDS.get(tier_value, 1e18)
        ),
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
    parser.add_argument(
        "--tier",
        choices=("T1", "T2", "T3", "T4"),
        default=None,
        help="require certification duration (T1/T2 >= 1h, T3/T4 >= 24h)",
    )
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
        tier=args.tier,
    )
    text = json.dumps(report, indent=2, default=str)
    if args.output:
        Path(args.output).parent.mkdir(parents=True, exist_ok=True)
        Path(args.output).write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0 if report["soak"]["pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
