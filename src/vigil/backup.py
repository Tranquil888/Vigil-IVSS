"""SQLite backup create/validate/stage-restore helpers."""

from __future__ import annotations

import os
import re
import shutil
import sqlite3
import time
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import quote

from .paths import backups_dir, db_path
from .permissions import private_dir, private_file

BACKUP_NAME_RE = re.compile(r"^vigil-[A-Za-z0-9_.-]+\.db$")
PENDING_NAME = "vigil.db.restore-pending"


def backup_root(config, data_path: Optional[Path] = None) -> Path:
    root = backups_dir(config, data_path)
    private_dir(root)
    return root


def list_backups(config, data_path: Optional[Path] = None) -> List[Dict[str, Any]]:
    root = backup_root(config, data_path)
    items = []
    for path in sorted(root.glob("vigil-*.db")):
        if path.is_file() and BACKUP_NAME_RE.match(path.name):
            items.append({"name": path.name, "size": path.stat().st_size})
    return items


def _backup_database(source_path: Path, target: Path) -> None:
    """Create a consistent SQLite backup including committed WAL pages."""
    source = sqlite3.connect(str(source_path))
    try:
        destination = sqlite3.connect(str(target))
        try:
            source.backup(destination)
        finally:
            destination.close()
    finally:
        source.close()
    private_file(target, 0o600)


def create_backup(config, data_path: Optional[Path] = None) -> Dict[str, Any]:
    root = backup_root(config, data_path)
    source_path = db_path(config, data_path)
    if not source_path.is_file() or source_path.stat().st_size <= 0:
        raise FileNotFoundError("database file is missing or empty")
    stamp = time.strftime("%Y%m%d-%H%M%S")
    target = None
    for attempt in range(8):
        candidate = (
            root / ("vigil-%s.db" % stamp)
            if attempt == 0
            else root / ("vigil-%s-%s.db" % (stamp, os.urandom(3).hex()))
        )
        try:
            descriptor = os.open(
                str(candidate), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600
            )
            os.close(descriptor)
            target = candidate
            break
        except FileExistsError:
            continue
    if target is None:
        raise OSError("could not allocate a unique backup filename")
    try:
        _backup_database(source_path, target)
        check = validate_backup(target)
        if not check.get("ok"):
            raise ValueError(check.get("reason") or "backup validation failed")
    except Exception:
        try:
            target.unlink()
        except OSError:
            pass
        raise
    private_file(target, 0o600)
    return {"name": target.name, "size": target.stat().st_size}


def resolve_backup(config, data_path: Optional[Path], name: str) -> Path:
    if not BACKUP_NAME_RE.match(str(name)):
        raise ValueError("invalid backup name")
    root = backup_root(config, data_path).resolve()
    candidate = (root / str(name)).resolve()
    try:
        candidate.relative_to(root)
    except ValueError as err:
        raise ValueError("backup path escapes backup directory") from err
    if not candidate.is_file():
        raise FileNotFoundError("backup not found")
    return candidate


def validate_backup(path: Path) -> Dict[str, Any]:
    target = Path(path)
    if not target.is_file():
        return {"ok": False, "reason": "backup file is missing"}
    try:
        uri = "file:%s?mode=ro" % quote(target.resolve().as_posix(), safe="/:")
        connection = sqlite3.connect(uri, uri=True, timeout=5)
        try:
            row = connection.execute("PRAGMA integrity_check").fetchone()
            integrity = str(row[0]) if row else "unknown"
            tables = {
                str(value[0])
                for value in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()
            }
            version = None
            if "schema_meta" in tables:
                found = connection.execute(
                    "SELECT value FROM schema_meta WHERE key='schema_version'"
                ).fetchone()
                version = str(found[0]) if found else None
        finally:
            connection.close()
    except (sqlite3.Error, OSError) as err:
        return {"ok": False, "reason": "could not open SQLite backup: %s" % err}
    required = {"person", "event"}
    if integrity.lower() != "ok":
        return {"ok": False, "reason": "SQLite integrity check failed: %s" % integrity}
    if not required.issubset(tables):
        return {"ok": False, "reason": "backup is missing required Vigil tables"}
    return {
        "ok": True,
        "reason": "verified",
        "schema_version": version,
        "size": target.stat().st_size,
    }


def stage_restore(
    config, data_path: Optional[Path], name: str
) -> Dict[str, Any]:
    source = resolve_backup(config, data_path, name)
    check = validate_backup(source)
    if not check.get("ok"):
        raise ValueError(check.get("reason") or "invalid backup")
    root = Path(data_path) if data_path is not None else db_path(config, data_path).parent
    private_dir(root)
    pending = root / PENDING_NAME
    temporary = root / (PENDING_NAME + ".tmp-" + os.urandom(4).hex())
    try:
        shutil.copy2(str(source), str(temporary))
        private_file(temporary, 0o600)
        os.replace(str(temporary), str(pending))
    finally:
        if temporary.exists():
            try:
                temporary.unlink()
            except OSError:
                pass
    private_file(pending, 0o600)
    return {
        "ok": True,
        "name": name,
        "restart_required": True,
        "schema_version": check.get("schema_version"),
    }


def pending_restore_path(database_path: Path) -> Path:
    return Path(database_path).parent / PENDING_NAME


def apply_pending_restore(database_path: Path) -> Optional[Dict[str, Any]]:
    """Apply a staged backup before any database connection is opened."""
    target = Path(database_path)
    if str(target) == ":memory:":
        return None
    pending = pending_restore_path(target)
    if not pending.is_file():
        return None
    check = validate_backup(pending)
    if not check.get("ok"):
        try:
            pending.unlink()
        except OSError:
            pass
        return {"applied": False, "reason": check.get("reason")}
    backup_path = None
    if target.exists() and target.stat().st_size > 0:
        backup_path = target.with_name(
            target.name
            + ".pre-restore-"
            + time.strftime("%Y%m%d-%H%M%S")
            + "-"
            + os.urandom(2).hex()
            + ".bak"
        )
        try:
            _backup_database(target, backup_path)
        except (sqlite3.Error, OSError) as err:
            try:
                if backup_path.exists():
                    backup_path.unlink()
            except OSError:
                pass
            return {
                "applied": False,
                "reason": "pre-restore backup failed: %s" % err,
            }
    # WAL/SHM sidecars belong to the old database and must not be replayed
    # against the restored file. The server must be stopped before startup
    # applies a staged restore, so these files are not in active use.
    for suffix in ("-wal", "-shm", "-journal"):
        sidecar = Path(str(target) + suffix)
        if sidecar.exists():
            try:
                sidecar.unlink()
            except OSError as err:
                return {
                    "applied": False,
                    "reason": "could not remove old database sidecar: %s" % err,
                }
    try:
        os.replace(str(pending), str(target))
    except OSError as err:
        return {"applied": False, "reason": "could not replace database: %s" % err}
    private_file(target, 0o600)
    return {
        "applied": True,
        "schema_version": check.get("schema_version"),
        "pre_restore_backup": str(backup_path) if backup_path else "",
    }
