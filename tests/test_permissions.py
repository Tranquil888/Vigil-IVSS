import os
from pathlib import Path

import pytest


def test_tight_chmod_is_noop_off_posix(monkeypatch):
    import vigil.permissions as permissions

    calls = []
    monkeypatch.setattr(permissions, "_POSIX", False)
    monkeypatch.setattr(
        permissions.os, "chmod", lambda path, mode: calls.append((path, mode))
    )

    permissions.tight_chmod(Path("x"), 0o600)

    assert calls == []


def test_tight_chmod_sets_mode_and_ignores_oserror(monkeypatch, tmp_path):
    import vigil.permissions as permissions

    calls = []
    monkeypatch.setattr(permissions, "_POSIX", True)
    monkeypatch.setattr(
        permissions.os, "chmod", lambda path, mode: calls.append((Path(path), mode))
    )

    permissions.tight_chmod(tmp_path, 0o700)
    assert calls == [(tmp_path, 0o700)]

    def fail(path, mode):
        raise OSError("not permitted")

    monkeypatch.setattr(permissions.os, "chmod", fail)
    permissions.tight_chmod(tmp_path, 0o600)


def test_private_dir_creates_directory_and_sets_posix_mode(monkeypatch, tmp_path):
    import vigil.permissions as permissions

    target = tmp_path / "nested" / "private"
    calls = []
    monkeypatch.setattr(permissions, "_POSIX", True)
    monkeypatch.setattr(
        permissions.os, "chmod", lambda path, mode: calls.append((Path(path), mode))
    )

    result = permissions.private_dir(target)

    assert result == target
    assert target.is_dir()
    assert calls[-1] == (target, 0o700)


def test_private_file_uses_private_mode(monkeypatch, tmp_path):
    import vigil.permissions as permissions

    target = tmp_path / "file.txt"
    target.write_text("x", encoding="utf-8")
    calls = []
    monkeypatch.setattr(permissions, "_POSIX", True)
    monkeypatch.setattr(
        permissions.os, "chmod", lambda path, mode: calls.append((Path(path), mode))
    )

    permissions.private_file(target)

    assert calls == [(target, 0o600)]


@pytest.mark.skipif(os.name == "nt", reason="POSIX file modes only")
def test_sqlite_database_and_sidecars_are_private_on_posix(tmp_path):
    import stat

    from sqlalchemy.dialects.sqlite import insert as sqlite_insert

    from vigil.storage.schema import (
        create_schema,
        make_engine,
        schema_meta,
    )

    data = tmp_path / "data"
    engine = create_schema(make_engine(data / "vigil.db"))
    try:
        assert (data.stat().st_mode & 0o777) == 0o700
        assert ((data / "vigil.db").stat().st_mode & 0o777) == 0o600
        with engine.begin() as conn:
            conn.execute(
                sqlite_insert(schema_meta)
                .values(key="test", value="1")
                .on_conflict_do_update(
                    index_elements=["key"], set_={"value": "1"}
                )
            )
        for suffix in ("", "-wal", "-shm", "-journal"):
            candidate = Path(str(data / "vigil.db") + suffix)
            if candidate.exists():
                assert stat.S_IMODE(candidate.stat().st_mode) == 0o600
    finally:
        engine.dispose()


@pytest.mark.skipif(os.name == "nt", reason="POSIX file modes only")
def test_app_data_config_logs_and_snapshots_are_private_on_posix(tmp_path):
    from tests.support import FakeBackend
    from vigil.config.loader import save_config
    from vigil.config.models import VigilConfig
    from vigil.core.app_context import AppContext
    from vigil.storage.snapshots import SnapshotStore

    config_path = tmp_path / "config" / "cfg.toml"
    config = VigilConfig()
    save_config(config_path, config)
    assert (config_path.stat().st_mode & 0o777) == 0o600
    assert (config_path.parent.stat().st_mode & 0o777) == 0o700

    config_path.chmod(0o644)
    save_config(config_path, config)
    assert (config_path.stat().st_mode & 0o777) == 0o600

    config_path.chmod(0o640)
    save_config(config_path, config)
    assert (config_path.stat().st_mode & 0o777) == 0o640

    data = tmp_path / "data"
    snapshots = SnapshotStore(data / "snapshots")
    assert (snapshots.directory.stat().st_mode & 0o777) == 0o700

    from vigil.telemetry.logging_setup import setup_logging
    import logging

    logger = setup_logging(data / "logs", force=True)
    logger.info("permission check")
    assert ((data / "logs").stat().st_mode & 0o777) == 0o700
    assert ((data / "logs" / "vigil.log").stat().st_mode & 0o777) == 0o600
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        handler.close()

    context = AppContext(
        VigilConfig(), data_path=data, backend=FakeBackend()
    )
    try:
        assert (data.stat().st_mode & 0o777) == 0o700
        person_id = context.people_store.add("Ann")
        photo = tmp_path / "photo.jpg"
        import cv2
        import numpy as np

        cv2.imwrite(str(photo), np.full((180, 180, 3), 90, dtype=np.uint8))
        assert context.add_person_photo(person_id, photo)[0]
        person = context.reader.person(person_id)
        assert person["avatar_path"]
        assert (Path(person["avatar_path"]).stat().st_mode & 0o777) == 0o600
        photo_rows = context.people_store.images(person_id)
        assert (Path(photo_rows[0]["path"]).stat().st_mode & 0o777) == 0o600
        snap = context.snapshots.save(
            np.full((48, 64, 3), 40, dtype=np.uint8), "front"
        )
        assert (Path(snap["path"]).stat().st_mode & 0o777) == 0o600
    finally:
        context.shutdown(timeout=1.0)
