"""Windows service wrapper and installer task wiring."""

from __future__ import annotations

import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def test_service_cli_requires_windows(monkeypatch, capsys):
    from vigil.cli import main

    monkeypatch.setattr(sys, "platform", "linux")
    code = main(["service", "status"])
    captured = capsys.readouterr()
    assert code == 2
    assert "windows" in (captured.out + captured.err).lower()


def test_install_validates_config_before_registration(tmp_path, monkeypatch):
    from vigil import service

    calls = []

    fake_wsu = types.SimpleNamespace(
        InstallService=lambda *a, **k: calls.append(("install", a, k)),
    )
    fake_ws = types.SimpleNamespace(SERVICE_AUTO_START=2, SERVICE_DEMAND_START=3)
    fake_sm = types.SimpleNamespace()
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setitem(sys.modules, "win32serviceutil", fake_wsu)
    monkeypatch.setitem(sys.modules, "win32service", fake_ws)
    monkeypatch.setitem(sys.modules, "servicemanager", fake_sm)
    missing = tmp_path / "missing.toml"
    with pytest.raises(service.ServiceError):
        service.install_service(config_path=missing, data_dir=tmp_path / "data")
    assert calls == []

    cfg = tmp_path / "config.toml"
    cfg.write_text("schema = 2\n", encoding="utf-8")
    result = service.install_service(
        config_path=cfg, data_dir=tmp_path / "data", start=False
    )
    assert result["ok"] is True
    assert result["service"] == "Vigil"
    assert len(calls) == 1
    kind, args, kwargs = calls[0]
    assert kind == "install"
    assert "Vigil" in args or kwargs.get("serviceName") == "Vigil"
    assert str(cfg) in kwargs.get("exeArgs", "")
    assert "service run" in kwargs.get("exeArgs", "")
    assert str(tmp_path / "data") in kwargs.get("exeArgs", "")


def test_missing_pywin32_is_clear(tmp_path, monkeypatch):
    from vigil import service

    cfg = tmp_path / "config.toml"
    cfg.write_text("schema = 2\n", encoding="utf-8")
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(service, "_load_pywin32", lambda: (_ for _ in ()).throw(service.ServiceError("pywin32")))
    with pytest.raises(service.ServiceError, match="pywin32"):
        service.install_service(config_path=cfg, data_dir=tmp_path / "data")


def test_installer_script_has_service_task_and_cleanup():
    iss = (ROOT / "packaging" / "vigil.iss").read_text(encoding="utf-8")
    assert 'Name: "service"' in iss
    assert "vigil-cli.exe" in iss
    assert "service install" in iss
    assert "[UninstallRun]" in iss
    assert "service stop" in iss or "service uninstall" in iss
    assert "PrivilegesRequired" in iss
    release = (ROOT / "scripts" / "release_check.ps1").read_text(encoding="utf-8")
    assert "vigil-cli.exe" in release


def test_pyproject_and_licenses_record_winservice_extra():
    import tomlkit

    data = tomlkit.parse((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    extra = data["project"]["optional-dependencies"]["winservice"]
    assert any("pywin32" in item for item in extra)
    licenses = (ROOT / "src" / "vigil" / "licenses.py").read_text(encoding="utf-8")
    assert "pywin32" in licenses.lower()
    bundle = (ROOT / "THIRD_PARTY_LICENSES.md").read_text(encoding="utf-8")
    assert "pywin32" in bundle.lower()
