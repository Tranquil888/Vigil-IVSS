"""Camera storage sizing calculator (decimal GB, matching vendor formulas)."""

from __future__ import annotations

from typing import Optional


def storage_gb(
    cameras: int,
    bitrate_mbps: float,
    days: float,
    *,
    audio_bitrate_mbps: float = 0.0,
    overhead_pct: float = 0.0,
) -> float:
    count = max(0, int(cameras))
    bitrate = max(0.0, float(bitrate_mbps)) + max(0.0, float(audio_bitrate_mbps))
    duration_s = max(0.0, float(days)) * 86400.0
    bytes_total = (
        count
        * bitrate
        * 1_000_000.0
        / 8.0
        * duration_s
        * (1.0 + max(0.0, float(overhead_pct)) / 100.0)
    )
    return bytes_total / 1_000_000_000.0


def estimate(
    cameras: int,
    bitrate_mbps: float,
    days: float,
    **kwargs,
) -> dict:
    gb = storage_gb(cameras, bitrate_mbps, days, **kwargs)
    return {
        "cameras": int(cameras),
        "bitrate_mbps": float(bitrate_mbps),
        "days": float(days),
        "storage_gb": round(gb, 3),
        "storage_tb": round(gb / 1000.0, 4),
        "formula": "cameras * bitrate_mbps / 8 * 86400 * days / 1000 GB",
    }
