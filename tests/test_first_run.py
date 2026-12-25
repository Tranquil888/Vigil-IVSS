"""Shared first-run setup used by the desktop wizard and setup helpers."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import pytest


def test_complete_first_run_setup_creates_admin_config_and_audit(tmp_path):
    from vigil.config.loader import load_config
    from vigil.first_run import complete_first_run_setup
    from vigil.storage.audit import AuditStore
    from vigil.storage.auth import AuthStore
    from vigil.paths import db_path
    from vigil.storage.schema import make_engine

    config_path = tmp_path / "config.toml"
    data_dir = tmp_path / "data"
    result = complete_first_run_setup(
        config_path,
        data_dir=data_dir,
        username="admin",
        password="password123",
        face_opt_in=False,
        enable_web=True,
        enable_recording=True,
        listen="127.0.0.1:18099",
        source="desktop-test",
    )
    assert result.created is True
    assert result.username == "admin"
    assert result.web_url == "http://127.0.0.1:18099"
    cfg = load_config(config_path)
    assert cfg.api.enabled is True
    assert cfg.api.listen == "127.0.0.1:18099"
    assert cfg.record.enabled is True
    assert cfg.face.detector == "none"
    store = AuthStore(make_engine(db_path(cfg, data_dir)))
    assert store.needs_setup() is False
    assert store.check_password("admin", "password123") is not None
    audit = AuditStore(store.engine).list(action="setup.complete")
    assert len(audit) == 1
    assert audit[0]["detail"]["source"] == "desktop-test"

    # Running it again must not replace the existing administrator.
    again = complete_first_run_setup(
        config_path,
        data_dir=data_dir,
        username="other",
        password="password456",
        source="desktop-test",
    )
    assert again.created is False
    assert again.username == "admin"
    assert store.check_password("admin", "password123") is not None
    assert store.check_password("other", "password456") is None


def test_complete_first_run_setup_validates_password_and_face_opt_in(tmp_path):
    from vigil.first_run import complete_first_run_setup
    from vigil.config.loader import load_config

    with pytest.raises(ValueError):
        complete_first_run_setup(
            tmp_path / "bad.toml",
            data_dir=tmp_path / "bad-data",
            username="admin",
            password="",
        )
    result = complete_first_run_setup(
        tmp_path / "face.toml",
        data_dir=tmp_path / "face-data",
        username="admin",
        password="password123",
        face_opt_in=True,
        enable_web=False,
        enable_recording=False,
    )
    assert result.created is True
    cfg = load_config(tmp_path / "face.toml")
    assert cfg.face.detector != "none"
    assert cfg.api.enabled is False
    assert cfg.record.enabled is False
    assert result.web_url == ""
