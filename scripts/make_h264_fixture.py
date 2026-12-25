"""Generate a tiny H.264 MP4 fixture for recording/browser tests.

Uses PyAV when available (its wheels include an encoder) and falls back to a
system FFmpeg. No media files are committed to the repository.
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
from pathlib import Path
from typing import Optional

import numpy as np


def make_h264_fixture(
    path: Path,
    *,
    seconds: float = 2.0,
    fps: int = 10,
    width: int = 160,
    height: int = 120,
) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    frames = max(1, int(round(float(seconds) * int(fps))))
    try:
        import av

        container = av.open(str(target), mode="w")
        try:
            stream = container.add_stream("libx264", rate=int(fps))
            stream.width = int(width)
            stream.height = int(height)
            stream.pix_fmt = "yuv420p"
            for index in range(frames):
                array = np.full(
                    (height, width, 3),
                    ((index * 11) % 235) + 10,
                    dtype=np.uint8,
                )
                array[0 : min(height, 8), 0 : min(width, 8 + index * 4)] = 245
                frame = av.VideoFrame.from_ndarray(array, format="bgr24")
                for packet in stream.encode(frame):
                    container.mux(packet)
            for packet in stream.encode():
                container.mux(packet)
        finally:
            container.close()
        if target.is_file() and target.stat().st_size > 0:
            return target
    except Exception:
        pass
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError(
            "cannot generate H.264 fixture: install PyAV (records extra) or FFmpeg"
        )
    command = [
        ffmpeg,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-f",
        "lavfi",
        "-i",
        "testsrc2=size=%dx%d:rate=%d:duration=%.3f"
        % (width, height, fps, seconds),
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-movflags",
        "+faststart",
        str(target),
    ]
    subprocess.run(command, check=True, timeout=60)
    return target


def main(argv: Optional[list] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", help="output .mp4 path")
    parser.add_argument("--seconds", type=float, default=2.0)
    parser.add_argument("--fps", type=int, default=10)
    parser.add_argument("--width", type=int, default=160)
    parser.add_argument("--height", type=int, default=120)
    args = parser.parse_args(argv)
    path = make_h264_fixture(
        Path(args.output),
        seconds=args.seconds,
        fps=args.fps,
        width=args.width,
        height=args.height,
    )
    print(path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
