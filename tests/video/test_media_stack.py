"""Media stack detection, explicit FFmpeg config, and honest diagnostics."""

from __future__ import annotations

import os
import stat
import sys
from pathlib import Path

import pytest

from vigil.config.models import CameraConfig, RecordConfig, VigilConfig
from vigil.diagnostics import build_report, format_report
from vigil.video.recording import (
    backend_status,
    ffmpeg_path,
    ffmpeg_resolution,
)


def _binary_name(stem: str) -> str:
    return stem + ".exe" if os.name == "nt" else stem


def _fake_binary(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"fake ffmpeg executable")
    return path


def test_ffmpeg_bin_config_selects_copy_backend(tmp_path, monkeypatch):
    binary = _fake_binary(tmp_path / "bin" / "ffmpeg-custom")
    monkeypatch.setattr("shutil.which", lambda *args, **kwargs: None)
    monkeypatch.delenv("VIGIL_FFMPEG", raising=False)
    cfg = VigilConfig(
        record={"enabled": True, "ffmpeg_bin": str(binary)},
        cameras=[CameraConfig(id="front", name="Front", source="rtsp://x/sub")],
    )
    record = cfg.record_for(cfg.cameras[0])
    assert record.ffmpeg_bin == str(binary)
    status = backend_status(cfg.record, record, record.ffmpeg_bin)
    assert status.mode == "ffmpeg_copy"
    assert status.available is True
    assert str(binary) in status.reason
    assert ffmpeg_path(record.ffmpeg_bin) == str(binary)


def test_explicit_missing_ffmpeg_does_not_claim_copy(tmp_path, monkeypatch):
    monkeypatch.setattr("shutil.which", lambda *args, **kwargs: None)
    monkeypatch.delenv("VIGIL_FFMPEG", raising=False)
    missing = tmp_path / "does-not-exist"
    record = RecordConfig(enabled=True, ffmpeg_bin=str(missing))
    resolved = ffmpeg_resolution(record.ffmpeg_bin)
    assert resolved.path is None
    assert resolved.source == "none"
    assert ffmpeg_path(record.ffmpeg_bin) is None
    status = backend_status(record, record, record.ffmpeg_bin)
    assert status.mode != "ffmpeg_copy"


def test_env_before_path_and_configured_before_env(tmp_path, monkeypatch):
    env_binary = _fake_binary(tmp_path / "env" / "ffmpeg")
    path_binary = _fake_binary(tmp_path / "path" / "ffmpeg")
    config_binary = _fake_binary(tmp_path / "config" / "ffmpeg")
    monkeypatch.setenv("VIGIL_FFMPEG", str(env_binary))
    monkeypatch.setattr("shutil.which", lambda *args, **kwargs: str(path_binary))

    resolved = ffmpeg_resolution()
    assert resolved.path == str(env_binary)
    assert resolved.source == "env"

    resolved = ffmpeg_resolution(str(config_binary))
    assert resolved.path == str(config_binary)
    assert resolved.source == "config"


def test_bundled_ffmpeg_is_detected_on_frozen_bundle(tmp_path, monkeypatch):
    exe = tmp_path / "Vigil" / _binary_name("Vigil")
    exe.parent.mkdir()
    exe.write_bytes(b"exe")
    bundled_ffmpeg = _fake_binary(exe.parent / _binary_name("ffmpeg"))
    path_binary = _fake_binary(tmp_path / "path" / _binary_name("ffmpeg"))

    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(exe))
    monkeypatch.delenv("VIGIL_FFMPEG", raising=False)
    monkeypatch.setattr("shutil.which", lambda *args, **kwargs: str(path_binary))

    resolved = ffmpeg_resolution()
    assert resolved.path == str(bundled_ffmpeg)
    assert resolved.source == "bundled"
    assert ffmpeg_path(None) == str(bundled_ffmpeg)


def test_frozen_bundle_internal_ffmpeg_layout(tmp_path, monkeypatch):
    exe = tmp_path / "Vigil" / _binary_name("Vigil")
    exe.parent.mkdir()
    exe.write_bytes(b"exe")
    bundled_ffmpeg = _fake_binary(
        exe.parent / "_internal" / _binary_name("ffmpeg")
    )
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(exe))
    monkeypatch.delenv("VIGIL_FFMPEG", raising=False)
    monkeypatch.setattr("shutil.which", lambda *args, **kwargs: None)

    assert ffmpeg_path(None) == str(bundled_ffmpeg)
    real_stat = Path.stat

    # A real POSIX path needs an executable bit; the fake file is sufficient
    # on Windows and harmless elsewhere because resolution only checks files.
    assert os.path.isfile(bundled_ffmpeg)


def test_config_rejects_control_characters_in_ffmpeg_bin():
    with pytest.raises(Exception):
        RecordConfig(ffmpeg_bin="ffmpeg\n--evil")
    with pytest.raises(Exception):
        RecordConfig(ffmpeg_bin="ffmpeg\x00")
    assert RecordConfig(ffmpeg_bin="").ffmpeg_bin == ""
    assert RecordConfig(ffmpeg_bin="C:/tools/ffmpeg.exe").ffmpeg_bin == "C:/tools/ffmpeg.exe"


class _FakeContext:
    def __init__(self, config):
        self.config = config
        self.data_path = Path(".")
        self.stats = lambda: {}
        self.reader = None


def test_doctor_reports_media_sources_and_never_fakes_copy(tmp_path, monkeypatch):
    monkeypatch.setattr("shutil.which", lambda *args, **kwargs: None)
    monkeypatch.delenv("VIGIL_FFMPEG", raising=False)
    monkeypatch.setattr("vigil.video.recording.pyav_available", lambda: False)
    cfg = VigilConfig(
        record={"enabled": True, "mode": "continuous"},
        cameras=[CameraConfig(id="front", name="Front", source="rtsp://x/sub")],
    )
    report = build_report(_FakeContext(cfg))
    media = report["media"]
    assert set(
        ("ffmpeg_path", "ffmpeg_source", "ffmpeg_version", "pyav_available", "record_backends")
    ) <= set(media)
    assert media["ffmpeg_source"] == "none"
    assert media["ffmpeg_path"] is None
    assert media["ffmpeg_version"] == ""
    assert media["pyav_available"] is False
    front = media["record_backends"]["front"]
    assert front["mode"] != "ffmpeg_copy"
    assert front["mode"] != "pyav_copy"
    assert front["mode"] == "opencv_reencode"
    text = format_report(report)
    assert "Media" in text
    assert "ffmpeg" in text.lower()
    assert "none" in text


def test_doctor_reports_configured_ffmpeg_source(tmp_path, monkeypatch):
    binary = _fake_binary(tmp_path / "ffmpeg-custom")
    cfg = VigilConfig(
        record={"enabled": True, "ffmpeg_bin": str(binary), "mode": "continuous"},
        cameras=[CameraConfig(id="front", name="Front", source="rtsp://x/sub")],
    )
    monkeypatch.setattr(
        "vigil.video.recording._probe_ffmpeg_version",
        lambda path: "ffmpeg version test",
    )
    report = build_report(_FakeContext(cfg))
    media = report["media"]
    assert media["ffmpeg_source"] == "config"
    assert media["ffmpeg_path"] == str(binary)
    assert media["ffmpeg_version"] == "ffmpeg version test"
    assert media["record_backends"]["front"]["mode"] == "ffmpeg_copy"
