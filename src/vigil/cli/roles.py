"""Role management commands. Reads SQLite directly; mutations use AppContext."""

from __future__ import annotations

import argparse
import json
import sys
from ..paths import db_path
from ..storage.db import Database
from ..storage.roles import RoleStore


def _common_parent() -> argparse.ArgumentParser:
    parent = argparse.ArgumentParser(add_help=False)
    parent.add_argument("--config", default=argparse.SUPPRESS)
    parent.add_argument("--data-dir", dest="data_dir", default=argparse.SUPPRESS)
    return parent


def register_roles_parser(subparsers, common_parent=None) -> None:
    common = common_parent or _common_parent()
    roles = subparsers.add_parser(
        "roles", parents=[common], help="manage built-in and custom people roles"
    )
    rsub = roles.add_subparsers(dest="roles_command", required=True)

    listing = rsub.add_parser("list", parents=[common], help="list roles")
    listing.add_argument("--json", action="store_true", help="print JSON")

    add = rsub.add_parser("add", parents=[common], help="add a custom role")
    add.add_argument("label")
    add.add_argument("--slug", default=None, help="role id; derived when omitted")
    add.add_argument(
        "--alert", action="store_true", help="raise an alert for sightings"
    )
    add.add_argument("--json", action="store_true", help="print JSON")

    update = rsub.add_parser("update", parents=[common], help="update a custom role")
    update.add_argument("slug")
    update.add_argument("--label", default=None)
    alert = update.add_mutually_exclusive_group()
    alert.add_argument("--alert", dest="alert", action="store_true", default=None)
    alert.add_argument("--no-alert", dest="alert", action="store_false")
    update.add_argument("--json", action="store_true", help="print JSON")

    delete = rsub.add_parser("delete", parents=[common], help="delete a custom role")
    delete.add_argument("slug")
    delete.add_argument("--json", action="store_true", help="print JSON")


def _emit(args, payload, text: str) -> None:
    if getattr(args, "json", False):
        print(json.dumps(payload, indent=2, default=str))
    else:
        print(text)


def _open_context(config, data_path, context_factory=None):
    if context_factory is None:
        from ..core.app_context import AppContext

        context_factory = AppContext
    return context_factory(config, data_path=data_path)


def cmd_roles_list(config, data_path, args) -> int:
    database = None
    try:
        database = Database(db_path(config, data_path)).create()
        rows = RoleStore(database.engine).list()
    except Exception as err:
        print("Vigil: could not read roles: %s" % err, file=sys.stderr)
        return 1
    finally:
        if database is not None:
            database.close()
    if getattr(args, "json", False):
        print(json.dumps(rows, indent=2, default=str))
    else:
        if not rows:
            print("No roles.")
        for role in rows:
            print(
                "%s\t%s\talert=%d\t%s"
                % (
                    role["slug"],
                    role["label"],
                    1 if role["alert"] else 0,
                    "builtin" if role["builtin"] else "custom",
                )
            )
    return 0


def cmd_roles_add(config, data_path, args, context_factory=None) -> int:
    context = None
    try:
        context = _open_context(config, data_path, context_factory)
        role = context.roles.add(args.label, slug=args.slug, alert=args.alert)
        _emit(
            args,
            role,
            "Added role %s: %s%s"
            % (role["slug"], role["label"], " (alerts)" if role["alert"] else ""),
        )
        return 0
    except Exception as err:
        print("Vigil: could not add the role: %s" % err, file=sys.stderr)
        return 1
    finally:
        if context is not None:
            context.shutdown(timeout=2.0)


def cmd_roles_update(config, data_path, args, context_factory=None) -> int:
    if args.label is None and args.alert is None:
        print(
            "Vigil: specify --label, --alert, or --no-alert.",
            file=sys.stderr,
        )
        return 2
    context = None
    try:
        context = _open_context(config, data_path, context_factory)
        role = context.roles.update(
            args.slug, label=args.label, alert=args.alert
        )
        refresh = getattr(context, "refresh_people_state", None)
        if callable(refresh):
            refresh()
        _emit(args, role, "Updated role %s: %s" % (role["slug"], role["label"]))
        return 0
    except Exception as err:
        print("Vigil: could not update the role: %s" % err, file=sys.stderr)
        return 1
    finally:
        if context is not None:
            context.shutdown(timeout=2.0)


def cmd_roles_delete(config, data_path, args, context_factory=None) -> int:
    context = None
    try:
        context = _open_context(config, data_path, context_factory)
        result = context.roles.delete(args.slug)
        refresh = getattr(context, "refresh_people_state", None)
        if callable(refresh):
            refresh()
        _emit(
            args,
            result,
            "Deleted role %s; %d person(s) moved to Resident."
            % (result["slug"], result["reassigned"]),
        )
        return 0
    except Exception as err:
        print("Vigil: could not delete the role: %s" % err, file=sys.stderr)
        return 1
    finally:
        if context is not None:
            context.shutdown(timeout=2.0)


def dispatch_roles(config, data_path, args, context_factory=None) -> int:
    action = getattr(args, "roles_command", None)
    if action == "list":
        return cmd_roles_list(config, data_path, args)
    if action == "add":
        return cmd_roles_add(config, data_path, args, context_factory=context_factory)
    if action == "update":
        return cmd_roles_update(
            config, data_path, args, context_factory=context_factory
        )
    if action == "delete":
        return cmd_roles_delete(
            config, data_path, args, context_factory=context_factory
        )
    return 2
