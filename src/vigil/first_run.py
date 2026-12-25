"""Shared first-run setup (desktop wizard and CLI helpers)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from .config.loader import load_config, resolve_data_dir, save_config
from .config.models import VigilConfig
from .paths import db_path
from .permissions import private_file
from .secrets import SecretStore
from .storage.audit import AuditStore
from .storage.auth import AuthStore
from .storage.db import Database


@dataclass
class FirstRunResult:
    created: bool
    config: VigilConfig
    config_path: Path
    data_dir: Path
    username: str
    user_id: Optional[int]
    web_url: str


def _web_url(listen: str, enabled: bool) -> str:
    if not enabled:
        return ""
    text = str(listen or "127.0.0.1:8080").strip()
    if text.startswith("["):
        host, sep, port = text.partition("]:")
        host = host.lstrip("[")
        text = host + (":" + port if sep else "")
    host, sep, port = text.rpartition(":")
    if not sep:
        host, port = text, "8080"
    if host in ("", "0.0.0.0", "::", "*"):
        host = "127.0.0.1"
    return "http://%s:%s" % (host, port)


def complete_first_run_setup(
    config_path: Path,
    *,
    username: str,
    password: str,
    data_dir: Optional[Path] = None,
    face_opt_in: bool = False,
    enable_web: bool = True,
    enable_recording: bool = True,
    listen: Optional[str] = None,
    storage_dir: Optional[str] = None,
    source: str = "desktop",
) -> FirstRunResult:
    """Create the first administrator and persist the first-run config.

    Existing administrators are never replaced. Raises ``ValueError`` for an
    invalid username, password, or config field.
    """
    target = Path(config_path)
    existed = target.exists()
    config = load_config(target)
    if listen:
        config.api.listen = str(listen)
    if enable_web:
        config.api.enabled = True
    if enable_recording:
        config.record.enabled = True
        if config.record.mode == "off":
            config.record.mode = "continuous"
    if storage_dir:
        config.storage.data_dir = str(storage_dir)
    if face_opt_in:
        if config.face.detector == "none":
            config.face.detector = "dlib_cnn"
    else:
        config.face.detector = "none"
    try:
        config = VigilConfig.model_validate(config.model_dump(mode="python"))
    except Exception as err:
        raise ValueError(str(err)) from err

    root: Optional[Path] = Path(data_dir) if data_dir is not None else (
        Path(config.storage.data_dir).expanduser()
        if config.storage.data_dir
        else None
    )
    database = Database(db_path(config, root)).create()
    created = False
    user_id: Optional[int] = None
    effective_username = str(username or "").strip()
    try:
        auth = AuthStore(database.engine)
        if auth.needs_setup():
            user_id = auth.create_user(
                effective_username, password, "admin"
            )
            AuditStore(database.engine).record(
                "setup.complete",
                username=effective_username,
                user_id=user_id,
                detail={
                    "face_opt_in": bool(face_opt_in),
                    "source": str(source),
                },
            )
            created = True
        else:
            existing = auth.list_users()
            if existing:
                effective_username = str(existing[0].get("username") or "")
                user_id = int(existing[0].get("id") or 0)
    finally:
        database.close()

    if created:
        if existed:
            backup = target.with_suffix(target.suffix + ".bak")
            backup.parent.mkdir(parents=True, exist_ok=True)
            temporary = backup.with_suffix(backup.suffix + ".tmp")
            temporary.write_bytes(target.read_bytes())
            private_file(temporary, 0o600)
            os.replace(str(temporary), str(backup))
        target.parent.mkdir(parents=True, exist_ok=True)
        save_config(
            target,
            config,
            secrets=SecretStore(resolve_data_dir(config, root)),
        )
    return FirstRunResult(
        created=created,
        config=config,
        config_path=target,
        data_dir=resolve_data_dir(config, root),
        username=effective_username,
        user_id=user_id,
        web_url=_web_url(config.api.listen, bool(config.api.enabled)),
    )


def needs_first_run(config_path: Path, data_dir: Optional[Path] = None) -> bool:
    """Return True when the target database has no administrator yet."""
    target = Path(config_path)
    config = load_config(target)
    root: Optional[Path] = Path(data_dir) if data_dir is not None else (
        Path(config.storage.data_dir).expanduser()
        if config.storage.data_dir
        else None
    )
    database = Database(db_path(config, root)).create()
    try:
        return AuthStore(database.engine).needs_setup()
    finally:
        database.close()
