"""People management commands. Reads SQLite directly; mutations use AppContext."""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

from ..paths import db_path
from ..storage.db import Database
from ..storage.reader import Reader


def _common_parent() -> argparse.ArgumentParser:
    parent = argparse.ArgumentParser(add_help=False)
    parent.add_argument("--config", default=argparse.SUPPRESS)
    parent.add_argument("--data-dir", dest="data_dir", default=argparse.SUPPRESS)
    return parent


def register_people_parser(subparsers, common_parent=None) -> None:
    common = common_parent or _common_parent()
    people = subparsers.add_parser(
        "people", parents=[common], help="manage people and face photos"
    )
    psub = people.add_subparsers(dest="people_command", required=True)

    listing = psub.add_parser("list", parents=[common], help="list people")
    listing.add_argument("--json", action="store_true", help="print JSON")

    add = psub.add_parser("add", parents=[common], help="add a person")
    add.add_argument("name")
    add.add_argument("--alias", default=None)
    add.add_argument("--role", default="resident")
    add.add_argument("--notes", default=None)
    add.add_argument("--no-notify", action="store_true")
    add.add_argument("--watchlist", action="store_true")
    add.add_argument("--threshold", type=float, default=None)
    add.add_argument("--disabled", action="store_true")
    add.add_argument("--photo", action="append", default=[], help="photo to import")
    add.add_argument("--json", action="store_true", help="print JSON")

    importer = psub.add_parser(
        "import", parents=[common], help="import face photos for a person"
    )
    importer.add_argument("person_id", type=int)
    importer.add_argument("photos", nargs="+")
    importer.add_argument("--json", action="store_true", help="print JSON")

    update = psub.add_parser("update", parents=[common], help="update a person")
    update.add_argument("person_id", type=int)
    update.add_argument("--name", default=None)
    update.add_argument("--alias", default=None)
    update.add_argument("--role", default=None)
    update.add_argument("--notes", default=None)
    enabled = update.add_mutually_exclusive_group()
    enabled.add_argument("--enable", action="store_true")
    enabled.add_argument("--disable", action="store_true")
    notify = update.add_mutually_exclusive_group()
    notify.add_argument("--notify", dest="notify", action="store_const", const=True, default=None)
    notify.add_argument("--no-notify", dest="notify", action="store_const", const=False)
    watch = update.add_mutually_exclusive_group()
    watch.add_argument("--watchlist", dest="watchlist", action="store_const", const=True, default=None)
    watch.add_argument("--no-watchlist", dest="watchlist", action="store_const", const=False)
    threshold = update.add_mutually_exclusive_group()
    threshold.add_argument("--threshold", type=float, default=None)
    threshold.add_argument("--clear-threshold", action="store_true")
    update.add_argument("--json", action="store_true", help="print JSON")

    delete = psub.add_parser("delete", parents=[common], help="delete a person")
    delete.add_argument("person_id", type=int)
    delete.add_argument("--yes", action="store_true", help="confirm deletion")
    delete.add_argument(
        "--delete-events",
        action="store_true",
        help="also delete events linked to this person",
    )
    delete.add_argument(
        "--delete-snapshots",
        action="store_true",
        help="with --delete-events, also delete snapshots no longer referenced",
    )
    delete.add_argument("--json", action="store_true", help="print JSON")

    export = psub.add_parser(
        "export", parents=[common], help="export a person's data (DSR)"
    )
    export.add_argument("person_id", type=int)
    export.add_argument("--json", action="store_true", help="print JSON")
    export.add_argument("--output", default=None, help="write JSON to a file")

    rebuild = psub.add_parser(
        "rebuild", parents=[common], help="rebuild embeddings and avatars"
    )
    rebuild.add_argument("--json", action="store_true", help="print JSON")

    calibration = psub.add_parser(
        "calibration", parents=[common], help="print a calibration/gallery report"
    )
    calibration.add_argument("--json", action="store_true", help="print JSON")
    calibration.add_argument("--output", default=None, help="write JSON report")


def _emit(args, payload, text: str) -> None:
    if getattr(args, "json", False):
        print(json.dumps(payload, indent=2, default=str))
    else:
        print(text)


def _public_person(row) -> dict:
    return {
        "id": int(row["id"]),
        "name": row.get("name") or "",
        "alias": row.get("alias"),
        "role": row.get("role") or "resident",
        "notes": row.get("notes") or "",
        "enabled": int(row.get("enabled", 1)),
        "notify_enabled": int(row.get("notify_enabled", 1)),
        "watchlist": int(row.get("watchlist", 0)),
        "threshold_override": row.get("threshold_override"),
        "avatar_path": row.get("avatar_path"),
    }


def _open_context(config, data_path, context_factory=None):
    if context_factory is None:
        from ..core.app_context import AppContext

        context_factory = AppContext
    return context_factory(config, data_path=data_path)


def cmd_people_list(config, data_path, args) -> int:
    database = None
    reader = None
    try:
        database = Database(db_path(config, data_path)).create()
        reader = Reader(database.path)
        rows = [_public_person(row) for row in reader.people()]
    except Exception as err:
        print("Vigil: could not read people: %s" % err, file=sys.stderr)
        return 1
    finally:
        if reader is not None:
            reader.close()
        if database is not None:
            database.close()
    if getattr(args, "json", False):
        print(json.dumps(rows, indent=2, default=str))
    else:
        if not rows:
            print("No people.")
        for row in rows:
            threshold = (
                "" if row["threshold_override"] is None else row["threshold_override"]
            )
            print(
                "%d\t%s\t%s\t%s\tenabled=%d\tnotify=%d\twatchlist=%d\tthreshold=%s"
                % (
                    row["id"],
                    row["name"],
                    row["role"],
                    row["alias"] or "",
                    row["enabled"],
                    row["notify_enabled"],
                    row["watchlist"],
                    threshold,
                )
            )
    return 0


def cmd_people_add(config, data_path, args, context_factory=None) -> int:
    context = None
    try:
        context = _open_context(config, data_path, context_factory)
        person_id = context.people_store.add(
            args.name,
            args.notes,
            not args.disabled,
            alias=args.alias,
            role=args.role,
            notify_enabled=not args.no_notify,
            watchlist=args.watchlist,
            threshold_override=args.threshold,
        )
        photos = []
        errors = []
        for path in args.photo or []:
            try:
                ok, message = context.add_person_photo(person_id, Path(path))
            except Exception as err:
                ok, message = False, str(err)
            photos.append({"path": str(path), "ok": bool(ok), "message": message})
            if not ok:
                errors.append("%s: %s" % (Path(path).name, message))
        context.rebuild_gallery()
        payload = {
            "id": int(person_id),
            "name": args.name,
            "photos": photos,
            "errors": errors,
        }
        _emit(
            args,
            payload,
            "Added person %d: %s%s"
            % (
                person_id,
                args.name,
                "" if not errors else " (%d photo error(s))" % len(errors),
            ),
        )
        for problem in errors:
            print("Vigil: %s" % problem, file=sys.stderr)
        return 1 if errors else 0
    except Exception as err:
        print("Vigil: could not add the person: %s" % err, file=sys.stderr)
        return 1
    finally:
        if context is not None:
            context.shutdown(timeout=2.0)


def cmd_people_import(config, data_path, args, context_factory=None) -> int:
    context = None
    try:
        context = _open_context(config, data_path, context_factory)
        if context.reader.person(args.person_id) is None:
            print("Vigil: person %d does not exist." % args.person_id, file=sys.stderr)
            return 1
        photos = []
        errors = []
        for path in args.photos:
            try:
                ok, message = context.add_person_photo(args.person_id, Path(path))
            except Exception as err:
                ok, message = False, str(err)
            photos.append({"path": str(path), "ok": bool(ok), "message": message})
            if not ok:
                errors.append("%s: %s" % (Path(path).name, message))
        payload = {"id": int(args.person_id), "photos": photos, "errors": errors}
        _emit(
            args,
            payload,
            "Imported %d photo(s), %d failed."
            % (sum(1 for item in photos if item["ok"]), len(errors)),
        )
        for problem in errors:
            print("Vigil: %s" % problem, file=sys.stderr)
        return 1 if errors else 0
    except Exception as err:
        print("Vigil: could not import the photo(s): %s" % err, file=sys.stderr)
        return 1
    finally:
        if context is not None:
            context.shutdown(timeout=2.0)


def cmd_people_update(config, data_path, args, context_factory=None) -> int:
    context = None
    try:
        context = _open_context(config, data_path, context_factory)
        existing = context.reader.person(args.person_id)
        if existing is None:
            print("Vigil: person %d does not exist." % args.person_id, file=sys.stderr)
            return 1
        name = args.name if args.name is not None else existing.get("name") or ""
        notes = args.notes if args.notes is not None else existing.get("notes")
        if args.enable:
            enabled = True
        elif args.disable:
            enabled = False
        else:
            enabled = bool(existing.get("enabled", 1))
        alias = args.alias if args.alias is not None else existing.get("alias")
        role = args.role if args.role is not None else existing.get("role") or "resident"
        notify = (
            args.notify
            if args.notify is not None
            else bool(existing.get("notify_enabled", 1))
        )
        watchlist = (
            args.watchlist
            if args.watchlist is not None
            else bool(existing.get("watchlist", 0))
        )
        if args.clear_threshold:
            threshold = None
        elif args.threshold is not None:
            threshold = args.threshold
        else:
            threshold = existing.get("threshold_override")
        context.people_store.update(
            args.person_id,
            name,
            notes,
            enabled,
            alias=alias,
            role=role,
            notify_enabled=notify,
            watchlist=watchlist,
            threshold_override=threshold,
        )
        context.rebuild_gallery()
        row = _public_person(context.reader.person(args.person_id) or existing)
        _emit(args, row, "Updated person %d: %s" % (args.person_id, row["name"]))
        return 0
    except Exception as err:
        print("Vigil: could not update the person: %s" % err, file=sys.stderr)
        return 1
    finally:
        if context is not None:
            context.shutdown(timeout=2.0)


def cmd_people_delete(config, data_path, args, context_factory=None) -> int:
    if not args.yes:
        print("Vigil: refusing to delete a person without --yes.", file=sys.stderr)
        return 2
    context = None
    try:
        context = _open_context(config, data_path, context_factory)
        if context.reader.person(args.person_id) is None:
            print("Vigil: person %d does not exist." % args.person_id, file=sys.stderr)
            return 1
        delete_events = bool(getattr(args, "delete_events", False))
        delete_snapshots = bool(getattr(args, "delete_snapshots", False))
        if (delete_events or delete_snapshots) and callable(
            getattr(context, "delete_person_data", None)
        ):
            result = context.delete_person_data(
                args.person_id,
                delete_events=delete_events,
                delete_snapshots=delete_snapshots,
            )
        else:
            delete = getattr(context, "delete_person", None)
            if callable(delete):
                delete(args.person_id)
            else:
                context.people_store.delete(args.person_id)
            context.rebuild_gallery()
            result = {"id": int(args.person_id), "deleted": True}
        try:
            from ..storage.audit import AuditStore

            AuditStore(context.database.engine).record(
                "people.delete",
                target=str(args.person_id),
                detail={
                    "delete_events": delete_events,
                    "delete_snapshots": delete_snapshots,
                    "source": "cli",
                },
                username="cli",
            )
        except Exception:
            pass
        _emit(args, result, "Deleted person %d." % args.person_id)
        return 0
    except Exception as err:
        print("Vigil: could not delete the person: %s" % err, file=sys.stderr)
        return 1
    finally:
        if context is not None:
            context.shutdown(timeout=2.0)


def cmd_people_export(config, data_path, args) -> int:
    database = None
    reader = None
    try:
        database = Database(db_path(config, data_path)).create()
        reader = Reader(database.path)
        person = reader.person(args.person_id)
        if person is None:
            print(
                "Vigil: person %d does not exist." % args.person_id,
                file=sys.stderr,
            )
            return 1
        images = reader.person_images(args.person_id)
        import numpy as np

        from ..config.loader import resolve_data_dir
        from ..secrets import SecretStore
        from ..storage.crypto import EmbeddingCipher

        cipher = None
        if getattr(config.privacy, "encrypt_embeddings", False):
            try:
                cipher = EmbeddingCipher(
                    SecretStore(resolve_data_dir(config, data_path))
                )
            except Exception:
                cipher = None
        embeddings = []
        for row in reader.embeddings(args.person_id):
            try:
                blob = row["vector"]
                if cipher is not None:
                    blob = cipher.decrypt(blob)
                vector = [float(value) for value in np.frombuffer(blob, dtype="<f4")]
            except Exception:
                vector = []
            embeddings.append(
                {
                    "model_id": row.get("model_id"),
                    "model_version": row.get("model_version"),
                    "dim": row.get("dim"),
                    "vector": vector,
                }
            )
        events = reader.events(limit=100000, person_id=int(args.person_id))
        payload = {
            "exported_at": time.time(),
            "person": _public_person(person),
            "images": [
                {
                    "id": row.get("id"),
                    "path": row.get("path"),
                    "sha256": row.get("sha256"),
                    "quality": row.get("quality"),
                    "added_at": row.get("added_at"),
                }
                for row in images
            ],
            "embeddings": embeddings,
            "events": events,
            "event_count": len(events),
        }
        try:
            from ..storage.audit import AuditStore

            AuditStore(reader.engine).record(
                "people.export",
                target=str(args.person_id),
                detail={"source": "cli", "events": len(events)},
                username="cli",
            )
        except Exception:
            pass
        text = json.dumps(payload, indent=2, default=str)
        output = getattr(args, "output", None)
        if output:
            import os
            import tempfile

            target = Path(output)
            target.parent.mkdir(parents=True, exist_ok=True)
            from ..permissions import private_file

            handle, temp_name = tempfile.mkstemp(
                prefix=target.name + ".", suffix=".tmp", dir=str(target.parent)
            )
            temporary = Path(temp_name)
            try:
                with os.fdopen(handle, "w", encoding="utf-8") as stream:
                    stream.write(text + "\n")
                private_file(temporary, 0o600)
                os.replace(str(temporary), str(target))
                private_file(target, 0o600)
            finally:
                if temporary.exists():
                    try:
                        temporary.unlink()
                    except OSError:
                        pass
            print("Exported person %d to %s." % (args.person_id, output))
        elif getattr(args, "json", False):
            print(text)
        else:
            print(
                "Person %d: %s (%d image(s), %d embedding(s), %d event(s))"
                % (
                    args.person_id,
                    payload["person"]["name"],
                    len(images),
                    len(embeddings),
                    len(events),
                )
            )
        return 0
    except Exception as err:
        print("Vigil: could not export the person: %s" % err, file=sys.stderr)
        return 1
    finally:
        if reader is not None:
            reader.close()
        if database is not None:
            database.close()


def cmd_people_rebuild(config, data_path, args, context_factory=None) -> int:
    context = None
    try:
        context = _open_context(config, data_path, context_factory)
        result = context.rebuild_embeddings()
        if result.get("reason"):
            print("Vigil: %s" % result["reason"], file=sys.stderr)
            return 1
        text = (
            "Embedded %d new photo(s), %d already indexed, %d failed. "
            "Gallery has %d person(s)."
            % (
                int(result.get("embedded", 0)),
                int(result.get("already", 0)),
                int(result.get("failed", 0)),
                int(result.get("people", 0)),
            )
        )
        _emit(args, result, text)
        return 0
    except Exception as err:
        print("Vigil: could not rebuild the gallery: %s" % err, file=sys.stderr)
        return 1
    finally:
        if context is not None:
            context.shutdown(timeout=2.0)


def cmd_people_calibration(config, data_path, args, context_factory=None) -> int:
    from ..calibration_report import build_calibration_report

    context = None
    try:
        context = _open_context(config, data_path, context_factory)
        report = build_calibration_report(context)
        text = json.dumps(report, indent=2, default=str)
        output = getattr(args, "output", None)
        if output:
            import os

            from ..permissions import private_dir, private_file

            target = Path(output)
            private_dir(target.parent)
            temporary = target.with_name(
                target.name + ".tmp-" + os.urandom(4).hex()
            )
            descriptor = os.open(
                str(temporary),
                os.O_WRONLY | os.O_CREAT | os.O_EXCL,
                0o600,
            )
            try:
                with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                    handle.write(text + "\n")
                os.replace(str(temporary), str(target))
            finally:
                if temporary.exists():
                    try:
                        temporary.unlink()
                    except OSError:
                        pass
            private_file(target, 0o600)
            print("Wrote calibration report to %s." % target)
        elif getattr(args, "json", False):
            print(text)
        else:
            print(
                "Model %s: %d people, %d photos, %d embeddings, %d warning(s)."
                % (
                    report["model_id"],
                    report["totals"]["people"],
                    report["totals"]["photos"],
                    report["totals"]["embeddings"],
                    len(report["warnings"]),
                )
            )
            for warning in report["warnings"]:
                print("  warning: %s" % warning)
        return 0
    except Exception as err:
        print("Vigil: could not build calibration report: %s" % err, file=sys.stderr)
        return 1
    finally:
        if context is not None:
            context.shutdown(timeout=2.0)


def dispatch_people(config, data_path, args, context_factory=None) -> int:
    action = getattr(args, "people_command", None)
    if action == "list":
        return cmd_people_list(config, data_path, args)
    if action == "add":
        return cmd_people_add(config, data_path, args, context_factory=context_factory)
    if action == "import":
        return cmd_people_import(config, data_path, args, context_factory=context_factory)
    if action == "update":
        return cmd_people_update(config, data_path, args, context_factory=context_factory)
    if action == "delete":
        return cmd_people_delete(config, data_path, args, context_factory=context_factory)
    if action == "export":
        return cmd_people_export(config, data_path, args)
    if action == "rebuild":
        return cmd_people_rebuild(config, data_path, args, context_factory=context_factory)
    if action == "calibration":
        return cmd_people_calibration(config, data_path, args, context_factory=context_factory)
    return 2
