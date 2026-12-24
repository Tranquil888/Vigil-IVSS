"""Storage sizing calculator CLI (wrapper around vigil.sizing)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from vigil.sizing import estimate  # noqa: E402


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cameras", type=int, default=4)
    parser.add_argument("--bitrate-mbps", type=float, default=2.0)
    parser.add_argument("--days", type=float, default=30.0)
    parser.add_argument("--audio-bitrate-mbps", type=float, default=0.0)
    parser.add_argument("--overhead-pct", type=float, default=0.0)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    result = estimate(
        args.cameras,
        args.bitrate_mbps,
        args.days,
        audio_bitrate_mbps=args.audio_bitrate_mbps,
        overhead_pct=args.overhead_pct,
    )
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        print(
            "%.1f GB for %d cameras at %.2f Mbps for %g days"
            % (
                result["storage_gb"],
                result["cameras"],
                result["bitrate_mbps"],
                result["days"],
            )
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
