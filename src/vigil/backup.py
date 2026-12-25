"""SQLite backup create/validate/stage-restore helpers."""

from __future__ import annotations

import logging
import os
import re
import shutil
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import quote

from .paths import backups_dir, db_path
from .permissions import private_dir, private_file

log = logging.getLogger(__name__)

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


def prune_backups(
    config, data_path: Optional[Path] = None, keep: int = 7
) -> List[str]:
    """Delete oldest scheduled backups, keeping the newest ``keep`` files."""
    keep = max(1, int(keep))
    root = backup_root(config, data_path)
    entries = []
    for path in root.glob("vigil-*.db"):
        if path.is_file() and BACKUP_NAME_RE.match(path.name):
            try:
                entries.append((path.stat().st_mtime, path.name, path))
            except OSError:
                continue
    entries.sort(key=lambda item: (item[0], item[1]))
    removed: List[str] = []
    for _mtime, name, path in entries[: max(0, len(entries) - keep)]:
        try:
            path.unlink()
            removed.append(name)
        except OSError:
            continue
    return removed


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
    required = {"schema_meta", "person", "event", "snapshot", "embedding"}
    if integrity.lower() != "ok":
        return {"ok": False, "reason": "SQLite integrity check failed: %s" % integrity}
    if not required.issubset(tables):
        return {"ok": False, "reason": "backup is missing required Vigil tables"}
    if not version or not str(version).isdigit():
        return {"ok": False, "reason": "backup is missing a valid schema version"}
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


class BackupScheduler(threading.Thread):
    """Periodic SQLite backup worker that prunes old copies by ``keep``."""

    def __init__(self, config, data_path: Optional[Path] = None) -> None:
        super().__init__(name="vigil-backup", daemon=True)
        self._config = config
        self._data_path = Path(data_path) if data_path is not None else None
        self._stop_event = threading.Event()
        self._wake = threading.Event()
        self._lock = threading.Lock()
        self._last_run = 0.0
        self._last_backup = ""
        self._last_error = ""
        self._runs = 0
        self._removed = 0

    def reconfigure(self, config) -> None:
        self._config = config
        self._wake.set()

    def status(self) -> Dict[str, Any]:
        backup_cfg = self._config.backup
        return {
            "enabled": bool(backup_cfg.enabled),
            "running": bool(self.is_alive() and not self._stop_event.is_set()),
            "interval_hours": float(backup_cfg.interval_hours),
            "keep": int(backup_cfg.keep),
            "runs": int(self._runs),
            "last_run": self._last_run,
            "last_backup": self._last_backup,
            "removed": int(self._removed),
            "last_error": self._last_error,
        }

    def run_once(self) -> Dict[str, Any]:
        with self._lock:
            backup_cfg = self._config.backup
            self._last_run = time.time()
            try:
                result = create_backup(self._config, self._data_path)
                removed = prune_backups(
                    self._config, self._data_path, keep=int(backup_cfg.keep)
                )
            except Exception as err:
                self._last_error = str(err)
                log.exception(
                    "scheduled backup failed",
                    extra={"event": "backup.scheduled_failed"},
                )
                return {"ok": False, "error": str(err)}
            self._last_backup = result["name"]
            self._last_error = ""
            self._runs += 1
            self._removed += len(removed)
            log.info(
                "scheduled backup created",
                extra={
                    "event": "backup.scheduled",
                    "detail": {"name": result["name"], "removed": removed},
                },
            )
            return {"ok": True, "name": result["name"], "removed": removed}

    def run(self) -> None:
        while not self._stop_event.is_set():
            backup_cfg = self._config.backup
            if not bool(backup_cfg.enabled):
                self._wake.wait(60.0)
                self._wake.clear()
                continue
            interval_s = max(60.0, float(backup_cfg.interval_hours) * 3600.0)
            now = time.time()
            remaining = (self._last_run + interval_s) - now if self._last_run else interval_s
            if remaining <= 0:
                self.run_once()
                continue
            self._wake.wait(min(remaining, 60.0))
            self._wake.clear()

    def stop(self, timeout: float = 3.0) -> None:
        self._stop_event.set()
        self._wake.set()
        if self.is_alive() and threading.current_thread() is not self:
            self.join(timeout=max(0.1, float(timeout)))
