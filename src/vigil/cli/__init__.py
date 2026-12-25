"""Headless command line interface. No Qt imports live in this package."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Optional, Sequence

from .. import __version__
from ..config.loader import ConfigError, default_config_path, load_config
from ..telemetry.redaction import redact_text
from .config import (
    cmd_config_diff,
    cmd_config_export,
    cmd_config_get,
    cmd_config_import,
    cmd_config_migrate,
    cmd_config_path,
    cmd_config_set,
    cmd_config_unset,
    cmd_config_validate,
    cmd_doctor,
    cmd_secrets_delete,
    cmd_secrets_list,
    cmd_secrets_set,
)

DEFAULT_COMMAND = None


def _common_parent() -> argparse.ArgumentParser:
    parent = argparse.ArgumentParser(add_help=False)
    parent.add_argument("--config", default=argparse.SUPPRESS)
    parent.add_argument("--data-dir", dest="data_dir", default=argparse.SUPPRESS)
    return parent


def build_parser() -> argparse.ArgumentParser:
    common = _common_parent()
    parser = argparse.ArgumentParser(
        prog="vigil",
        description="Vigil headless server and management CLI.",
    )
    parser.add_argument("--config", default=None, help="path to config.toml")
    parser.add_argument(
        "--data-dir", dest="data_dir", default=None, help="override the data directory"
    )
    parser.add_argument(
        "--version", action="version", version="Vigil %s" % __version__
    )
    sub = parser.add_subparsers(dest="command")

    serve = sub.add_parser(
        "serve", parents=[common], help="run the headless service in the foreground"
    )
    serve.add_argument(
        "--log-stderr",
        action="store_true",
        help="also write JSON logs to stderr",
    )

    sub.add_parser(
        "gui", parents=[common], help="launch the desktop GUI (requires the gui extra)"
    )

    doctor = sub.add_parser(
        "doctor", parents=[common], help="print a diagnostics report"
    )
    doctor.add_argument("--json", action="store_true", help="print JSON")

    config_parser = sub.add_parser(
        "config", parents=[common], help="inspect and validate configuration"
    )
    config_sub = config_parser.add_subparsers(dest="config_command", required=True)
    config_sub.add_parser("path", parents=[common], help="print the config path")
    validate = config_sub.add_parser(
        "validate", parents=[common], help="validate config and vault secrets"
    )
    validate.add_argument("--json", action="store_true", help="print JSON")
    get_cmd = config_sub.add_parser(
        "get", parents=[common], help="print one dotted config key"
    )
    get_cmd.add_argument("key")
    set_cmd = config_sub.add_parser(
        "set", parents=[common], help="set one dotted config key"
    )
    set_cmd.add_argument("key")
    set_cmd.add_argument("value")
    unset_cmd = config_sub.add_parser(
        "unset", parents=[common], help="remove one dotted config key"
    )
    unset_cmd.add_argument("key")
    diff_cmd = config_sub.add_parser(
        "diff", parents=[common], help="compare two config files"
    )
    diff_cmd.add_argument("--other", required=True, help="other config file")
    config_sub.add_parser(
        "migrate", parents=[common], help="back up and migrate config to schema 2"
    )
    sizing = sub.add_parser(
        "sizing", parents=[common], help="estimate recording storage needs"
    )
    sizing.add_argument("--cameras", type=int, required=True)
    sizing.add_argument("--bitrate-mbps", type=float, required=True)
    sizing.add_argument("--days", type=float, required=True)
    sizing.add_argument("--audio-bitrate-mbps", type=float, default=0.0)
    sizing.add_argument("--overhead-pct", type=float, default=0.0)
    sizing.add_argument("--json", action="store_true")
    export_cmd = config_sub.add_parser(
        "export", parents=[common], help="export effective config"
    )
    export_cmd.add_argument("--output", default=None)
    export_cmd.add_argument("--format", choices=("toml", "json"), default="toml")
    import_cmd = config_sub.add_parser(
        "import", parents=[common], help="validate and import a config file"
    )
    import_cmd.add_argument("input_file", help="config file to import")

    secrets_parser = sub.add_parser(
        "secrets", parents=[common], help="manage encrypted camera sources"
    )
    secrets_sub = secrets_parser.add_subparsers(dest="secrets_command", required=True)
    secret_set = secrets_sub.add_parser(
        "set",
        parents=[common],
        help="store a camera source from stdin in the secret vault",
    )
    secret_set.add_argument("camera_id")
    secret_set.add_argument(
        "--stdin",
        action="store_true",
        required=True,
        help="read the source URL from stdin instead of process arguments",
    )
    secrets_list = secrets_sub.add_parser(
        "list", parents=[common], help="list camera ids with stored secrets"
    )
    secrets_list.add_argument("--json", action="store_true", help="print JSON")
    secret_delete = secrets_sub.add_parser(
        "delete", parents=[common], help="delete a stored camera secret"
    )
    secret_delete.add_argument("camera_id")

    from .events import register_events_parser
    from .licenses import register_licenses_parser
    from .people import register_people_parser
    from .roles import register_roles_parser

    from .backup import register_backup_parser
    from .clusters import register_clusters_parser
    from .models import register_models_parser
    from .service import register_service_parser
    from .setup import register_setup_parser

    register_roles_parser(sub, common)
    register_people_parser(sub, common)
    register_events_parser(sub, common)
    register_clusters_parser(sub, common)
    register_licenses_parser(sub)
    register_setup_parser(sub, common)
    register_models_parser(sub, common)
    register_backup_parser(sub, common)
    register_service_parser(sub, common)
    return parser


def _data_path(args) -> Optional[Path]:
    value = getattr(args, "data_dir", None)
    return Path(value) if value else None


def main(
    argv: Optional[Sequence[str]] = None,
    *,
    context_factory=None,
) -> int:
    parser = build_parser()
    try:
        args = parser.parse_args(list(argv) if argv is not None else None)
    except SystemExit as err:
        return int(err.code or 0)

    command = getattr(args, "command", None)
    if command is None:
        parser.print_help()
        return 0

    if command == "config":
        action = getattr(args, "config_command", None)
        if action == "path":
            return cmd_config_path(args)
        handlers = {
            "get": cmd_config_get,
            "set": cmd_config_set,
            "unset": cmd_config_unset,
            "diff": cmd_config_diff,
            "migrate": cmd_config_migrate,
            "export": cmd_config_export,
            "import": cmd_config_import,
        }
        if action in handlers:
            return handlers[action](args)

    if command == "licenses":
        from .licenses import cmd_licenses

        return cmd_licenses(args)
    if command == "sbom":
        from .licenses import cmd_sbom

        return cmd_sbom(args)
    if command == "setup":
        from .setup import run_setup

        return run_setup(args)
    if command == "sizing":
        from .sizing import cmd_sizing

        return cmd_sizing(args)

    if command == "serve":
        from ..server import run_server

        if getattr(args, "log_stderr", False):
            import os

            os.environ["VIGIL_LOG_STDERR"] = "1"
        config_path = (
            Path(args.config) if getattr(args, "config", None) else None
        )
        return run_server(config_path, _data_path(args))

    if command == "service":
        from .service import dispatch_service

        return dispatch_service(args)

    if command == "gui":
        config_path = Path(args.config) if getattr(args, "config", None) else None
        data_path = _data_path(args)
        try:
            from ..app import main as gui_main
        except Exception as err:
            print("Vigil: the GUI is not available: %s" % err, file=sys.stderr)
            return 2
        try:
            return int(
                gui_main(
                    [],
                    config_path=config_path,
                    data_path=data_path,
                )
                or 0
            )
        except ModuleNotFoundError as err:
            if "PySide6" in str(err):
                print(
                    "Vigil: the GUI extra is not installed. "
                    "Install it with: pip install 'vigil[gui]'",
                    file=sys.stderr,
                )
                return 2
            raise

    config_path = Path(args.config) if getattr(args, "config", None) else None
    try:
        config = load_config(config_path)
    except ConfigError as err:
        print("Vigil: %s" % redact_text(str(err)), file=sys.stderr)
        return 2
    data_path = _data_path(args)

    if command == "doctor":
        return cmd_doctor(config, data_path, args, context_factory=context_factory)
    if command == "config":
        return cmd_config_validate(config, data_path, args)
    if command == "secrets":
        action = getattr(args, "secrets_command", None)
        if action == "set":
            return cmd_secrets_set(config, data_path, args)
        if action == "list":
            return cmd_secrets_list(config, data_path, args)
        if action == "delete":
            return cmd_secrets_delete(config, data_path, args)
        return 2
    if command == "roles":
        from .roles import dispatch_roles

        return dispatch_roles(config, data_path, args, context_factory=context_factory)
    if command == "people":
        from .people import dispatch_people

        return dispatch_people(config, data_path, args, context_factory=context_factory)
    if command == "events":
        from .events import dispatch_events

        return dispatch_events(config, data_path, args)
    if command == "models":
        from .models import dispatch_models

        return dispatch_models(config, data_path, args)
    if command == "clusters":
        from .clusters import dispatch_clusters

        return dispatch_clusters(config, data_path, args)
    if command == "backup":
        from .backup import dispatch_backup

        return dispatch_backup(config, data_path, args)
    parser.print_help()
    return 2
