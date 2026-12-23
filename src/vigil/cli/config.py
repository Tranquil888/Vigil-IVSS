"""Config, doctor, and secret-vault CLI commands."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Optional

from ..config.loader import default_config_path
from ..diagnostics import build_report, format_report
from ..paths import data_dir
from ..secrets import SecretError, SecretStore, resolve_camera_sources


def cmd_config_path(args) -> int:
    configured = getattr(args, "config", None)
    path = Path(configured) if configured else default_config_path()
    print(str(path))
    return 0


def cmd_config_validate(config, data_path, args) -> int:
    copy = config.model_copy(deep=True)
    if any(camera.source == "vault" for camera in copy.cameras):
        try:
            store = SecretStore(data_dir(config, data_path))
            resolve_camera_sources(copy, store)
        except SecretError as err:
            print("Vigil: %s" % err, file=sys.stderr)
            return 2
        missing = [camera.id for camera in copy.cameras if camera.source == "vault"]
        if missing:
            print(
                "Vigil: no stored secret for camera(s): %s" % ", ".join(missing),
                file=sys.stderr,
            )
            return 2
    cameras = len(config.cameras)
    enabled = sum(1 for camera in config.cameras if camera.enabled)
    if getattr(args, "json", False):
        print(
            json.dumps(
                {"ok": True, "cameras": cameras, "enabled": enabled},
                indent=2,
            )
        )
    else:
        print("Config OK: %d camera(s), %d enabled." % (cameras, enabled))
    return 0


def cmd_doctor(config, data_path, args, context_factory=None) -> int:
    from ..core.app_context import AppContext

    factory = context_factory or AppContext
    context = None
    try:
        context = factory(config, data_path=data_path)
        report = build_report(context)
        if getattr(args, "json", False):
            print(json.dumps(report, indent=2, default=str))
        else:
            print(format_report(report))
        return 0
    except Exception as err:
        print("Vigil: doctor failed: %s" % err, file=sys.stderr)
        return 1
    finally:
        if context is not None:
            try:
                context.shutdown(timeout=2.0)
            except Exception:
                pass


def _store(config, data_path) -> SecretStore:
    return SecretStore(data_dir(config, data_path))


def cmd_secrets_set(config, data_path, args) -> int:
    if not getattr(args, "stdin", False):
        print(
            "Vigil: pipe the camera source into stdin and pass --stdin.",
            file=sys.stderr,
        )
        return 2
    value = sys.stdin.readline().strip()
    if not value:
        print("Vigil: a camera source URL is required on stdin.", file=sys.stderr)
        return 2
    try:
        _store(config, data_path).set(args.camera_id, value)
    except (SecretError, OSError) as err:
        print("Vigil: could not store the secret: %s" % err, file=sys.stderr)
        return 1
    print("Stored secret for camera %s." % args.camera_id)
    return 0


def cmd_secrets_list(config, data_path, args) -> int:
    try:
        keys = _store(config, data_path).keys()
    except (SecretError, OSError) as err:
        print("Vigil: could not read secrets: %s" % err, file=sys.stderr)
        return 1
    if getattr(args, "json", False):
        print(json.dumps(keys, indent=2))
    else:
        for key in keys:
            print(key)
    return 0


def cmd_secrets_delete(config, data_path, args) -> int:
    try:
        deleted = _store(config, data_path).delete(args.camera_id)
    except (SecretError, OSError) as err:
        print("Vigil: could not delete the secret: %s" % err, file=sys.stderr)
        return 1
    if not deleted:
        print("Vigil: no secret stored for camera %s." % args.camera_id, file=sys.stderr)
        return 1
    print("Deleted secret for camera %s." % args.camera_id)
    return 0
