"""Storage sizing CLI helper."""

from __future__ import annotations

import json
import sys

from ..sizing import estimate


def cmd_sizing(args) -> int:
    result = estimate(
        args.cameras,
        args.bitrate_mbps,
        args.days,
        audio_bitrate_mbps=args.audio_bitrate_mbps,
        overhead_pct=args.overhead_pct,
    )
    if getattr(args, "json", False):
        print(json.dumps(result, indent=2))
    else:
        print(
            "%.1f GB (%.2f TB) for %d camera(s) at %.2f Mbps for %g days."
            % (
                result["storage_gb"],
                result["storage_tb"],
                result["cameras"],
                result["bitrate_mbps"],
                result["days"],
            )
        )
    return 0
