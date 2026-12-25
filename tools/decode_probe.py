"""Probe actual decode acceleration for one source (short, on-demand).

    python tools/decode_probe.py --source rtsp://... --mode auto --frames 30 --json

Reports requested/actual/decoder and frames/s; never claims hardware unless
the source reports it. No frames are written to disk.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any, Dict, Optional

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from vigil.telemetry.redaction import redact_text  # noqa: E402
from vigil.video.ffmpeg_source import FFmpegSource  # noqa: E402
from vigil.video.source import OpenCVSource  # noqa: E402


def probe(
    source: str,
    *,
    mode: str = "auto",
    frames: int = 30,
    ffmpeg_bin: Optional[str] = None,
    width: int = 640,
    height: int = 360,
    rtsp_transport: str = "tcp",
) -> Dict[str, Any]:
    requested = str(mode or "auto").lower()
    started = time.perf_counter()
    if requested in ("auto", "none"):
        backend = OpenCVSource(source, hw_accel=requested)
    else:
        backend = FFmpegSource(
            source,
            mode=requested,
            width=width,
            height=height,
            ffmpeg_bin=ffmpeg_bin,
            rtsp_transport=rtsp_transport,
        )
    read = 0
    ok = False
    error = ""
    try:
        ok = bool(backend.open())
        if ok:
            for _ in range(max(1, int(frames))):
                frame = backend.read()
                if frame is None:
                    break
                read += 1
    except Exception as err:
        error = redact_text(str(err))
    finally:
        try:
            backend.close()
        except Exception:
            pass
    elapsed = max(1e-6, time.perf_counter() - started)
    status = (
        backend.hardware_acceleration()
        if hasattr(backend, "hardware_acceleration")
        else {}
    )
    return {
        "source": redact_text(source),
        "backend": type(backend).__name__,
        "opened": ok,
        "frames_read": read,
        "seconds": round(elapsed, 3),
        "fps": round(read / elapsed, 2) if read else 0.0,
        "requested": status.get("requested", requested),
        "actual": status.get("actual", "software" if not ok else "unknown"),
        "decoder": status.get("decoder", ""),
        "fallback": bool(status.get("fallback", False)),
        "available": bool(status.get("available", ok)),
        "reason": status.get("reason") or error,
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", required=True)
    parser.add_argument(
        "--mode",
        default="auto",
        choices=("auto", "none", "nvdec", "qsv", "vaapi", "d3d11va", "videotoolbox"),
    )
    parser.add_argument("--frames", type=int, default=30)
    parser.add_argument("--ffmpeg-bin", default=None)
    parser.add_argument("--width", type=int, default=640)
    parser.add_argument("--height", type=int, default=360)
    parser.add_argument("--rtsp-transport", choices=("tcp", "udp"), default="tcp")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    report = probe(
        args.source,
        mode=args.mode,
        frames=args.frames,
        ffmpeg_bin=args.ffmpeg_bin,
        width=args.width,
        height=args.height,
        rtsp_transport=args.rtsp_transport,
    )
    print(json.dumps(report, indent=2))
    return 0 if report["opened"] and report["frames_read"] > 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
