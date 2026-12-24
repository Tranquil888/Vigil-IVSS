"""Event log read/export commands. Reads SQLite directly, no workers or Qt."""

from __future__ import annotations

import argparse
import csv
import json
import sys
import time
from pathlib import Path

from ..core.records import EventType
from ..export import csv_cell
from ..paths import db_path
from ..storage.db import Database
from ..storage.reader import Reader

TYPE_LABELS = {
    EventType.MOTION: "Motion",
    EventType.KNOWN_FACE: "Known face",
    EventType.STRANGER: "Stranger",
    EventType.UNCERTAIN_FACE: "Uncertain",
    EventType.PERSON: "Person",
    EventType.VEHICLE: "Vehicle",
    EventType.ANIMAL: "Animal",
    EventType.PACKAGE: "Package",
    EventType.OBJECT: "Object",
    EventType.RULE: "Rule",
    EventType.CAMERA_OFFLINE: "Camera offline",
    EventType.CAMERA_ONLINE: "Camera online",
}

CSV_COLUMNS = (
    "id",
    "time",
    "camera",
    "type",
    "person",
    "score",
    "zone",
    "unknown_cluster",
)


def _common_parent() -> argparse.ArgumentParser:
    parent = argparse.ArgumentParser(add_help=False)
    parent.add_argument("--config", default=argparse.SUPPRESS)
    parent.add_argument("--data-dir", dest="data_dir", default=argparse.SUPPRESS)
    return parent


def _limit(value: str) -> int:
    try:
        number = int(value)
    except ValueError as err:
        raise argparse.ArgumentTypeError(
            "limit must be between 1 and 1000"
        ) from err
    if not 1 <= number <= 1000:
        raise argparse.ArgumentTypeError("limit must be between 1 and 1000")
    return number


def _add_filters(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--limit", type=_limit, default=50)
    parser.add_argument("--camera", default=None)
    parser.add_argument("--type", dest="event_type", choices=EventType.ALL, default=None)
    parser.add_argument("--since-hours", type=float, default=None)


def register_events_parser(subparsers, common_parent=None) -> None:
    common = common_parent or _common_parent()
    events = subparsers.add_parser(
        "events", parents=[common], help="inspect and export the event log"
    )
    esub = events.add_subparsers(dest="events_command", required=True)
    listing = esub.add_parser("list", parents=[common], help="list events")
    _add_filters(listing)
    listing.add_argument("--json", action="store_true", help="print JSON")

    export = esub.add_parser("export", parents=[common], help="export events")
    _add_filters(export)
    export.add_argument("--output", required=True, help="destination file")
    export.add_argument(
        "--format", dest="format", choices=("csv", "json"), default="csv"
    )


def _format_time(value) -> str:
    if not value:
        return ""
    try:
        return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(float(value)))
    except (TypeError, ValueError, OSError):
        return str(value)


def _person_label(row, names) -> str:
    person_id = row.get("person_id")
    if person_id is not None:
        return names.get(int(person_id), "#%d" % int(person_id))
    if row.get("type") == EventType.STRANGER:
        cluster_id = row.get("unknown_cluster_id")
        return "Unknown #%s" % cluster_id if cluster_id else "Unknown"
    if row.get("type") == EventType.UNCERTAIN_FACE:
        return "Uncertain"
    return ""


def _query(config, data_path, args):
    database = None
    reader = None
    try:
        database = Database(db_path(config, data_path)).create()
        reader = Reader(database.path)
        names = {int(row["id"]): row["name"] for row in reader.people()}
        since = None
        if getattr(args, "since_hours", None) is not None:
            since = time.time() - float(args.since_hours) * 3600.0
        rows = reader.events(
            limit=int(getattr(args, "limit", 50) or 50),
            camera_id=getattr(args, "camera", None) or None,
            event_type=getattr(args, "event_type", None) or None,
            since=since,
        )
        return rows, names
    finally:
        if reader is not None:
            reader.close()
        if database is not None:
            database.close()


def _rows_for_output(rows, names):
    output = []
    for row in rows:
        item = dict(row)
        item["time"] = _format_time(row.get("ts_start"))
        item["type_label"] = TYPE_LABELS.get(row.get("type"), row.get("type") or "")
        item["person"] = _person_label(row, names)
        output.append(item)
    return output


def cmd_events_list(config, data_path, args) -> int:
    try:
        rows, names = _query(config, data_path, args)
    except Exception as err:
        print("Vigil: could not read events: %s" % err, file=sys.stderr)
        return 1
    items = _rows_for_output(rows, names)
    if getattr(args, "json", False):
        print(json.dumps(items, indent=2, default=str))
        return 0
    if not items:
        print("No events match.")
        return 0
    for item in items:
        print(
            "%s\t%s\t%s\t%s\t%s\t%s"
            % (
                item["id"],
                item["time"],
                item["camera_id"],
                item["type_label"],
                item["person"],
                "" if item.get("score") is None else "%.3f" % float(item["score"]),
            )
        )
    return 0


def cmd_events_export(config, data_path, args) -> int:
    try:
        rows, names = _query(config, data_path, args)
    except Exception as err:
        print("Vigil: could not read events: %s" % err, file=sys.stderr)
        return 1
    items = _rows_for_output(rows, names)
    target = Path(args.output)
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        if args.format == "json":
            target.write_text(
                json.dumps(items, indent=2, default=str), encoding="utf-8"
            )
        else:
            with target.open("w", newline="", encoding="utf-8") as handle:
                writer = csv.DictWriter(handle, fieldnames=list(CSV_COLUMNS))
                writer.writeheader()
                for item in items:
                    writer.writerow(
                        {
                            "id": item.get("id"),
                            "time": csv_cell(item["time"]),
                            "camera": csv_cell(item.get("camera_id") or ""),
                            "type": csv_cell(item["type_label"]),
                            "person": csv_cell(item["person"]),
                            "score": (
                                ""
                                if item.get("score") is None
                                else "%.3f" % float(item["score"])
                            ),
                            "zone": csv_cell(item.get("zone") or ""),
                            "unknown_cluster": csv_cell(
                                item.get("unknown_cluster_id") or ""
                            ),
                        }
                    )
    except OSError as err:
        print("Vigil: could not write %s: %s" % (target, err), file=sys.stderr)
        return 1
    print("Exported %d event(s) to %s." % (len(items), target))
    return 0


def dispatch_events(config, data_path, args) -> int:
    action = getattr(args, "events_command", None)
    if action == "list":
        return cmd_events_list(config, data_path, args)
    if action == "export":
        return cmd_events_export(config, data_path, args)
    return 2
