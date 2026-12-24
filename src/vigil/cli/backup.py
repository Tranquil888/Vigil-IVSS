"""Database backup commands: list, create, restore (staged for next launch)."""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path

from ..backup import create_backup, list_backups, stage_restore, validate_backup, resolve_backup


def _common_parent() -> argparse.ArgumentParser:
    parent = argparse.ArgumentParser(add_help=False)
    parent.add_argument("--config", default=argparse.SUPPRESS)
    parent.add_argument("--data-dir", dest="data_dir", default=argparse.SUPPRESS)
    return parent


def register_backup_parser(subparsers, common_parent=None) -> None:
    common = common_parent or _common_parent()
    backup = subparsers.add_parser(
        "backup", parents=[common], help="create, inspect and restore SQLite backups"
    )
    bsub = backup.add_subparsers(dest="backup_command", required=True)
    listing = bsub.add_parser("list", parents=[common], help="list backups")
    listing.add_argument("--json", action="store_true")
    create = bsub.add_parser("create", parents=[common], help="create a backup now")
    create.add_argument("--json", action="store_true")
    verify = bsub.add_parser("verify", parents=[common], help="verify a backup")
    verify.add_argument("name")
    verify.add_argument("--json", action="store_true")
    restore = bsub.add_parser(
        "restore", parents=[common], help="stage a verified backup for next launch"
    )
    restore.add_argument("name")
    restore.add_argument("--yes", action="store_true")
    restore.add_argument("--json", action="store_true")


def dispatch_backup(config, data_path, args) -> int:
    action = getattr(args, "backup_command", None)
    try:
        if action == "list":
            items = list_backups(config, data_path)
            if getattr(args, "json", False):
                print(json.dumps(items, indent=2))
            else:
                for item in items:
                    print("%s\t%d" % (item["name"], item["size"]))
                if not items:
                    print("No backups.")
            return 0
        if action == "create":
            result = create_backup(config, data_path)
            if getattr(args, "json", False):
                print(json.dumps(result, indent=2))
            else:
                print("Created %s (%d bytes)." % (result["name"], result["size"]))
            return 0
        if action == "verify":
            path = resolve_backup(config, data_path, args.name)
            result = validate_backup(path)
            if getattr(args, "json", False):
                print(json.dumps(result, indent=2))
            else:
                print("%s: %s (%s)" % (args.name, "OK" if result["ok"] else "FAILED", result.get("reason", "")))
            return 0 if result["ok"] else 1
        if action == "restore":
            if not getattr(args, "yes", False):
                print(
                    "Vigil: refusing to stage a restore without --yes.",
                    file=sys.stderr,
                )
                return 2
            result = stage_restore(config, data_path, args.name)
            if getattr(args, "json", False):
                print(json.dumps(result, indent=2))
            else:
                print(
                    "Staged restore from %s. Restart Vigil to apply it; the current DB is backed up first."
                    % args.name
                )
            return 0
    except FileNotFoundError as err:
        print("Vigil: %s" % err, file=sys.stderr)
        return 1
    except (ValueError, OSError, sqlite3.Error) as err:
        print("Vigil: %s" % err, file=sys.stderr)
        return 2
    return 2
