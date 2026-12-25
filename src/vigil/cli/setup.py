"""First-run setup wizard: admin account, API, storage and face opt-in."""

from __future__ import annotations

import os
import sys
from pathlib import Path

from ..prompts import read_secret

from ..config.loader import default_config_path, load_config, resolve_data_dir, save_config
from ..paths import db_path
from ..secrets import SecretStore
from ..storage.audit import AuditStore
from ..storage.auth import AuthStore
from ..storage.db import Database
from ..storage.schema import create_schema, make_engine


def register_setup_parser(subparsers, common_parent) -> None:
    setup = subparsers.add_parser(
        "setup",
        parents=[common_parent],
        help="first-run setup wizard (admin account, API, face opt-in)",
    )
    setup.add_argument("--username", default=None)
    setup.add_argument("--password", default=None)
    setup.add_argument("--listen", default=None, help="web listen HOST:PORT")
    setup.add_argument("--storage-dir", default=None, help="storage.data_dir")
    setup.add_argument(
        "--accept-face-biometrics",
        action="store_true",
        help="explicitly enable biometric face recognition (off by default)",
    )
    setup.add_argument(
        "--no-face-opt-in",
        action="store_true",
        help="keep biometric face recognition disabled (default)",
    )
    setup.add_argument(
        "--no-api",
        action="store_true",
        help="do not enable the local web/API server",
    )
    setup.add_argument(
        "--non-interactive",
        action="store_true",
        help="fail instead of prompting for missing values",
    )


def _prompt(label: str) -> str:
    sys.stdout.write(label)
    sys.stdout.flush()
    return sys.stdin.readline().strip()


def _password(args) -> str:
    if args.password:
        return str(args.password)
    if args.non_interactive:
        raise ValueError("--password is required in non-interactive mode")
    first = read_secret("Admin password (typing is masked): ")
    second = read_secret("Confirm password: ")
    if not first:
        raise ValueError("password must not be empty")
    if first != second:
        raise ValueError("passwords do not match")
    return first


def run_setup(args) -> int:
    configured = getattr(args, "config", None)
    target = Path(configured) if configured else default_config_path()
    existed = target.exists()
    try:
        config = load_config(target)
    except Exception as err:
        print("Vigil: %s" % err, file=sys.stderr)
        return 2
    data_path_arg = getattr(args, "data_dir", None)
    data_path = Path(data_path_arg) if data_path_arg else None
    if args.listen:
        try:
            config.api.listen = str(args.listen)
        except Exception as err:
            print("Vigil: invalid --listen: %s" % err, file=sys.stderr)
            return 2
    if not args.no_api:
        config.api.enabled = True
    if args.storage_dir:
        config.storage.data_dir = str(args.storage_dir)

    explicit_face = bool(args.accept_face_biometrics)
    if explicit_face and args.no_face_opt_in:
        print(
            "Vigil: --accept-face-biometrics and --no-face-opt-in are mutually exclusive.",
            file=sys.stderr,
        )
        return 2
    if args.no_face_opt_in:
        opt_in = False
    elif explicit_face:
        opt_in = True
    elif not existed:
        opt_in = False
    elif args.non_interactive:
        opt_in = config.face.detector != "none"
    else:
        answer = _prompt(
            "Enable biometric face recognition? This processes biometric data; "
            "confirm you have a lawful basis and have shown notices [y/N]: "
        )
        opt_in = answer.strip().lower() in ("y", "yes")
    if not opt_in:
        config.face.detector = "none"
    elif config.face.detector == "none":
        config.face.detector = "dlib_cnn"

    username = args.username
    if not username:
        if args.non_interactive:
            print("Vigil: --username is required in non-interactive mode.", file=sys.stderr)
            return 2
        username = _prompt("Admin username [admin]: ") or "admin"
    try:
        password = _password(args)
    except (ValueError, EOFError) as err:
        print("Vigil: %s" % err, file=sys.stderr)
        return 2

    root = Path(data_path) if data_path is not None else (
        Path(config.storage.data_dir).expanduser()
        if config.storage.data_dir
        else None
    )
    database = Database(db_path(config, root)).create()
    try:
        auth = AuthStore(database.engine)
        if not auth.needs_setup():
            print("Vigil: an administrator account already exists; setup was not changed.")
            return 0
        try:
            user_id = auth.create_user(str(username), password, "admin")
        except ValueError as err:
            print("Vigil: %s" % err, file=sys.stderr)
            return 2
        AuditStore(database.engine).record(
            "setup.complete",
            username=str(username),
            user_id=user_id,
            detail={"face_opt_in": bool(opt_in), "source": "cli"},
        )
    finally:
        database.close()

    try:
        if target.exists():
            backup = target.with_suffix(target.suffix + ".bak")
            backup.parent.mkdir(parents=True, exist_ok=True)
            temporary = backup.with_suffix(backup.suffix + ".tmp")
            temporary.write_bytes(target.read_bytes())
            from ..permissions import private_file

            private_file(temporary, 0o600)
            os.replace(str(temporary), str(backup))
        target.parent.mkdir(parents=True, exist_ok=True)
        save_config(
            target,
            config,
            secrets=SecretStore(resolve_data_dir(config, root)),
        )
    except Exception as err:
        print("Vigil: could not save config: %s" % err, file=sys.stderr)
        return 1
    print("Setup complete.")
    print("  config: %s" % target)
    print("  data:   %s" % resolve_data_dir(config, root))
    print("  admin:  %s" % username)
    print("  face recognition: %s" % ("enabled (explicit opt-in)" if opt_in else "disabled"))
    if config.api.enabled:
        print("  web UI: http://%s" % config.api.listen)
        print("Next: open the web UI, add a camera on the Cameras page, enable")
        print("recording in Settings/TOML, then check Diagnostics or `vigil doctor --json`.")
    else:
        print("Next: add cameras with `vigil config set cameras ...` or the GUI,")
        print("then run `vigil doctor --json`.")
    return 0
