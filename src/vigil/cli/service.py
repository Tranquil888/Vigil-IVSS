"""CLI wrapper for the optional Windows service lifecycle."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .. import service


def _common_parent() -> argparse.ArgumentParser:
    parent = argparse.ArgumentParser(add_help=False)
    parent.add_argument("--config", default=argparse.SUPPRESS)
    parent.add_argument("--data-dir", dest="data_dir", default=argparse.SUPPRESS)
    return parent


def register_service_parser(subparsers, common_parent=None) -> None:
    common = common_parent or _common_parent()
    parser = subparsers.add_parser(
        "service",
        parents=[common],
        help="install/control Vigil as a Windows service (pywin32 optional)",
    )
    actions = parser.add_subparsers(dest="service_command", required=True)
    install = actions.add_parser("install", parents=[common], help="install and start the service")
    install.add_argument("--no-start", action="store_true", help="do not start after install")
    install.add_argument("--manual", action="store_true", help="manual start instead of boot")
    for name in ("uninstall", "start", "stop", "status", "run"):
        actions.add_parser(name, parents=[common])


def _paths(args):
    cfg = getattr(args, "config", None)
    data = getattr(args, "data_dir", None)
    return (Path(cfg) if cfg else None, Path(data) if data else None)


def dispatch_service(args) -> int:
    action = getattr(args, "service_command", None)
    cfg, data = _paths(args)
    try:
        if action == "install":
            result = service.install_service(
                config_path=cfg,
                data_dir=data,
                start=not bool(getattr(args, "no_start", False)),
                auto_start=not bool(getattr(args, "manual", False)),
            )
        elif action == "uninstall":
            result = service.uninstall_service()
        elif action == "start":
            result = service.start_service()
        elif action == "stop":
            result = service.stop_service()
        elif action == "status":
            result = service.service_status()
        elif action == "run":
            return service.run_service(config_path=cfg, data_dir=data)
        else:
            return 2
    except service.ServiceError as err:
        print("Vigil: %s" % err, file=sys.stderr)
        return 2
    print(json.dumps(result, default=str))
    return 0
