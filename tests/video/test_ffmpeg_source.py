"""FFmpeg decode source: arguments, fallback, frame reading and cleanup."""

from __future__ import annotations

import io
import subprocess
import threading
import time
from pathlib import Path

import numpy as np
import pytest

from vigil.config.models import CameraConfig, VigilConfig
from vigil.video.ffmpeg_source import FFmpegSource, build_ffmpeg_command
from vigil.video.manager import _default_factory
from vigil.video.source import FakeSource, OpenCVSource


class FakeProcess:
    def __init__(self, stdout=None, stderr=None, returncode=None, on_terminate=None):
        self.stdout = stdout if stdout is not None else io.BytesIO()
        self.stderr = stderr if stderr is not None else io.BytesIO()
        self._returncode = returncode
        self.terminated = False
        self.killed = False
        self.waited = []
        self.on_terminate = on_terminate
        self.pid = 4242

    def poll(self):
        return self._returncode

    def terminate(self):
        self.terminated = True
        if self.on_terminate:
            self.on_terminate(self)
        elif self._returncode is None:
            self._returncode = 0

    def kill(self):
        self.killed = True
        self._returncode = -9

    def wait(self, timeout=None):
        self.waited.append(timeout)
        if self._returncode is None:
            raise subprocess.TimeoutExpired("ffmpeg", timeout or 0)
        return self._returncode


def test_build_command_modes_and_credentials():
    for mode, expected in (
        ("nvdec", "cuda"),
        ("qsv", "qsv"),
        ("d3d11va", "d3d11va"),
        ("videotoolbox", "videotoolbox"),
        ("none", "none"),
    ):
        command = build_ffmpeg_command(
            "rtsp://admin:supersecret@10.0.0.5/sub",
            mode=mode,
            width=320,
            height=180,
            ffmpeg_bin="/opt/ffmpeg",
        )
        assert command[0] == "/opt/ffmpeg"
        joined = " ".join(command)
        assert "-hwaccel" in command
        assert expected in command
        assert "-rtsp_transport" in command
        assert "tcp" in command
        assert "-f" in command and "rawvideo" in command
        assert "bgr24" in command
        assert "pipe:1" in command
        assert "320:180" in joined
        assert "-an" in command
    vaapi = build_ffmpeg_command(
        "rtsp://host/sub", mode="vaapi", width=64, height=48, ffmpeg_bin="ffmpeg"
    )
    assert "-vaapi_device" in vaapi


def test_ffmpeg_args_and_redacted_description(monkeypatch):
    source = FFmpegSource(
        "rtsp://admin:supersecret@10.0.0.5/sub",
        mode="nvdec",
        width=64,
        height=48,
        ffmpeg_bin="/fake/ffmpeg",
        startup_grace_s=0.0,
    )
    assert "supersecret" not in source.describe()
    captured = {}

    def fake_popen(command, **kwargs):
        captured["command"] = command
        captured["kwargs"] = kwargs
        payload = b"\x10" * (64 * 48 * 3)
        return FakeProcess(stdout=io.BytesIO(payload))

    monkeypatch.setattr("subprocess.Popen", fake_popen)
    assert source.open() is True
    try:
        assert captured["command"][0] == "/fake/ffmpeg"
        assert "cuda" in captured["command"]
        assert "-i" in captured["command"]
        frame = source.read()
        assert frame is not None
        assert frame.shape == (48, 64, 3)
        assert frame.dtype == np.uint8
        assert source.read() is None
        status = source.hardware_acceleration()
        assert status["requested"] == "nvdec"
        assert "actual" in status
    finally:
        source.close()


def test_ffmpeg_source_falls_back_when_process_exits():
    exit_process = FakeProcess(returncode=1)
    fallback = FakeSource(frame_count=10)
    opened = []
    source = FFmpegSource(
        "rtsp://host/sub",
        mode="qsv",
        width=64,
        height=48,
        ffmpeg_bin="/fake/ffmpeg",
        startup_grace_s=0.05,
        fallback=fallback,
        popen_factory=lambda *a, **k: exit_process,
    )
    assert source.open() is True
    try:
        opened.append(True)
        assert source.read() is not None
        status = source.hardware_acceleration()
        assert status["requested"] == "qsv"
        assert status["actual"] == "software"
        assert status["fallback"] is True
        assert "fallback" in status["reason"].lower()
        assert exit_process.waited
    finally:
        source.close()
    assert opened


def test_ffmpeg_source_reaps_process_on_close_and_stop(monkeypatch):
    process = FakeProcess()
    source = FFmpegSource(
        "rtsp://host/sub",
        mode="d3d11va",
        width=64,
        height=48,
        ffmpeg_bin="ffmpeg",
        startup_grace_s=0.0,
        popen_factory=lambda *a, **k: process,
    )
    assert source.open() is True
    source.close()
    assert process.terminated is True
    assert process.waited

    # If graceful termination times out, kill and wait again.
    stubborn = FakeProcess()
    stubborn.terminate = lambda: setattr(stubborn, "terminated", True)
    source2 = FFmpegSource(
        "rtsp://host/sub",
        mode="vaapi",
        width=64,
        height=48,
        ffmpeg_bin="ffmpeg",
        startup_grace_s=0.0,
        popen_factory=lambda *a, **k: stubborn,
        close_timeout_s=0.01,
    )
    assert source2.open() is True
    source2.close()
    assert stubborn.terminated is True
    assert stubborn.killed is True
    assert len(stubborn.waited) >= 2


def test_manager_selects_ffmpeg_source_for_explicit_decode_mode(tmp_path, monkeypatch):
    fake = tmp_path / "ffmpeg"
    fake.write_bytes(b"x")
    monkeypatch.setattr("vigil.video.manager.ffmpeg_path", lambda *a: str(fake))
    config = VigilConfig(
        hardware={"decode": "nvdec"},
        cameras=[
            CameraConfig(
                id="cam",
                name="Cam",
                source="rtsp://host/sub",
                analysis_stream="sub",
            )
        ],
    )
    source = _default_factory(config)(config.cameras[0])
    assert isinstance(source, FFmpegSource)
    assert source.mode == "nvdec"
    assert "supersecret" not in source.describe()
    # Without an explicit hardware mode the existing OpenCV source stays in use.
    plain = VigilConfig(
        cameras=[
            CameraConfig(id="cam", name="Cam", source="rtsp://host/sub")
        ]
    )
    assert isinstance(_default_factory(plain)(plain.cameras[0]), OpenCVSource)


def test_ffmpeg_source_falls_back_to_opencv_when_process_exits(tmp_path, monkeypatch):
    fake = tmp_path / "ffmpeg"
    fake.write_bytes(b"x")
    monkeypatch.setattr("vigil.video.manager.ffmpeg_path", lambda *a: str(fake))
    config = VigilConfig(
        hardware={"decode": "nvdec"},
        cameras=[
            CameraConfig(id="cam", name="Cam", source="rtsp://127.0.0.1:1/sub")
        ],
    )
    source = _default_factory(config)(config.cameras[0])
    exit_process = FakeProcess(returncode=1)
    source._popen_factory = lambda *a, **k: exit_process
    source.startup_grace_s = 0.01
    # No live RTSP source exists, so the fallback OpenCV open also fails, but
    # the status must honestly report software fallback and no hardware claim.
    assert source.open() is False
    status = source.hardware_acceleration()
    assert status["actual"] == "software"
    assert status["fallback"] is True
    assert exit_process.waited
