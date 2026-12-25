"""Local RTSP farm helper for real soak/certification runs.

Starts an optional MediaMTX RTSP server and N FFmpeg publishers that generate
4MP H.264 test streams, then reaps every child on stop. Commands are list
arguments (never shell=True). Use a licensed/appropriate MediaMTX build and
FFmpeg build for your environment; no third-party binary is downloaded here.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List, Optional


def build_publisher_command(
    camera_index: int,
    *,
    width: int = 2688,
    height: int = 1520,
    fps: int = 15,
    port: int = 8554,
    ffmpeg: str = "ffmpeg",
    duration_s: Optional[float] = None,
) -> List[str]:
    url = "rtsp://127.0.0.1:%d/cam%02d" % (int(port), int(camera_index))
    command = [
        str(ffmpeg),
        "-hide_banner",
        "-loglevel",
        "error",
        "-re",
        "-f",
        "lavfi",
        "-i",
        "testsrc2=size=%dx%d:rate=%d" % (int(width), int(height), int(fps)),
        "-c:v",
        "libx264",
        "-preset",
        "ultrafast",
        "-tune",
        "zerolatency",
        "-pix_fmt",
        "yuv420p",
        "-f",
        "rtsp",
        "-rtsp_transport",
        "tcp",
        url,
    ]
    if duration_s is not None:
        command.extend(["-t", str(float(duration_s))])
    return command


def build_farm_commands(
    cameras: int,
    *,
    width: int = 2688,
    height: int = 1520,
    fps: int = 15,
    port: int = 8554,
    ffmpeg: str = "ffmpeg",
    duration_s: Optional[float] = None,
) -> List[List[str]]:
    return [
        build_publisher_command(
            index,
            width=width,
            height=height,
            fps=fps,
            port=port,
            ffmpeg=ffmpeg,
            duration_s=duration_s,
        )
        for index in range(1, max(0, int(cameras)) + 1)
    ]


class RtspFarm:
    def __init__(
        self,
        cameras: int,
        *,
        width: int = 2688,
        height: int = 1520,
        fps: int = 15,
        port: int = 8554,
        ffmpeg: str = "ffmpeg",
        mediamtx: Optional[str] = None,
        duration_s: Optional[float] = None,
    ) -> None:
        self.cameras = int(cameras)
        self.width = int(width)
        self.height = int(height)
        self.fps = int(fps)
        self.port = int(port)
        self.ffmpeg = ffmpeg
        self.mediamtx = mediamtx
        self.duration_s = duration_s
        self.processes: List[subprocess.Popen] = []
        self.temp_dir: Optional[Path] = None

    @property
    def sources(self) -> List[str]:
        return [
            "rtsp://127.0.0.1:%d/cam%02d" % (self.port, index)
            for index in range(1, self.cameras + 1)
        ]

    def start(self) -> "RtspFarm":
        if self.mediamtx:
            env = dict(os.environ)
            env.setdefault("MTX_RTSP", "yes")
            env.setdefault("MTX_RTSPADDRESS", "127.0.0.1:%d" % self.port)
            env.setdefault("MTX_RTMP", "no")
            env.setdefault("MTX_HLS", "no")
            env.setdefault("MTX_WEBRTC", "no")
            env.setdefault("MTX_SRT", "no")
            env.setdefault("MTX_API", "no")
            process = subprocess.Popen(
                [str(self.mediamtx)],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                env=env,
            )
            self.processes.append(process)
            time.sleep(0.8)
        for command in build_farm_commands(
            self.cameras,
            width=self.width,
            height=self.height,
            fps=self.fps,
            port=self.port,
            ffmpeg=self.ffmpeg,
            duration_s=self.duration_s,
        ):
            self.processes.append(
                subprocess.Popen(
                    command,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
            )
        return self

    def stop(self, timeout: float = 3.0) -> None:
        for process in reversed(self.processes):
            if process.poll() is None:
                try:
                    process.terminate()
                except Exception:
                    pass
        deadline = time.monotonic() + max(0.1, float(timeout))
        for process in reversed(self.processes):
            if process.poll() is None:
                try:
                    process.wait(timeout=max(0.05, deadline - time.monotonic()))
                except Exception:
                    try:
                        process.kill()
                    except Exception:
                        pass
                    try:
                        process.wait(timeout=1.0)
                    except Exception:
                        pass
        self.processes = []


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cameras", type=int, default=2)
    parser.add_argument("--width", type=int, default=2688)
    parser.add_argument("--height", type=int, default=1520)
    parser.add_argument("--fps", type=int, default=15)
    parser.add_argument("--port", type=int, default=8554)
    parser.add_argument("--seconds", type=float, default=10.0)
    parser.add_argument("--ffmpeg", default=shutil.which("ffmpeg") or "ffmpeg")
    parser.add_argument("--mediamtx", default=shutil.which("mediamtx"))
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    if not args.mediamtx:
        print(
            "Vigil: --mediamtx PATH is required (or put mediamtx on PATH); "
            "this tool never downloads binaries.",
            file=sys.stderr,
        )
        return 2
    if not args.ffmpeg or not Path(args.ffmpeg).is_file():
        if not shutil.which(args.ffmpeg):
            print("Vigil: FFmpeg executable not found.", file=sys.stderr)
            return 2
    farm = RtspFarm(
        args.cameras,
        width=args.width,
        height=args.height,
        fps=args.fps,
        port=args.port,
        ffmpeg=args.ffmpeg,
        mediamtx=args.mediamtx,
    )
    started = time.time()
    try:
        farm.start()
        time.sleep(max(0.1, float(args.seconds)))
    finally:
        farm.stop()
    report = {
        "cameras": args.cameras,
        "width": args.width,
        "height": args.height,
        "fps": args.fps,
        "seconds": args.seconds,
        "sources": farm.sources,
        "started_at": started,
        "stopped_at": time.time(),
    }
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
