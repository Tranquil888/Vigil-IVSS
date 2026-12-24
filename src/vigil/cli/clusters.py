"""Unknown-visitor cluster commands: list, merge, split, promote, delete."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from ..paths import db_path, snapshots_dir
from ..storage.audit import AuditStore
from ..storage.clusters import ClusterStore
from ..storage.db import Database
from ..storage.people import PeopleStore
from ..storage.recordings import resolve_under


def _common_parent() -> argparse.ArgumentParser:
    parent = argparse.ArgumentParser(add_help=False)
    parent.add_argument("--config", default=argparse.SUPPRESS)
    parent.add_argument("--data-dir", dest="data_dir", default=argparse.SUPPRESS)
    return parent


def register_clusters_parser(subparsers, common_parent=None) -> None:
    common = common_parent or _common_parent()
    clusters = subparsers.add_parser(
        "clusters", parents=[common], help="review unknown visitor clusters"
    )
    csub = clusters.add_subparsers(dest="clusters_command", required=True)
    listing = csub.add_parser("list", parents=[common], help="list clusters")
    listing.add_argument("--json", action="store_true")
    listing.add_argument("--limit", type=int, default=100)
    merge = csub.add_parser("merge", parents=[common], help="merge source into target")
    merge.add_argument("source", type=int)
    merge.add_argument("target", type=int)
    merge.add_argument("--json", action="store_true")
    promote = csub.add_parser("promote", parents=[common], help="promote to a person")
    promote.add_argument("cluster_id", type=int)
    promote.add_argument("name")
    promote.add_argument("--role", default="resident")
    promote.add_argument("--json", action="store_true")
    split = csub.add_parser("split", parents=[common], help="split events to a new cluster")
    split.add_argument("cluster_id", type=int)
    split.add_argument("event_ids", type=int, nargs="+")
    split.add_argument("--json", action="store_true")
    delete = csub.add_parser("delete", parents=[common], help="delete a cluster")
    delete.add_argument("cluster_id", type=int)
    delete.add_argument("--yes", action="store_true")
    delete.add_argument(
        "--keep-events", action="store_true", help="unlink events instead of deleting"
    )
    delete.add_argument(
        "--delete-snapshots", action="store_true", help="also delete orphan snapshots"
    )
    delete.add_argument("--json", action="store_true")


def _emit(args, payload, text: str) -> None:
    if getattr(args, "json", False):
        print(json.dumps(payload, indent=2, default=str))
    else:
        print(text)


def _database(config, data_path):
    return Database(db_path(config, data_path)).create()


def _cluster_store(config, database, data_path):
    cipher = None
    if getattr(getattr(config, "privacy", None), "encrypt_embeddings", False):
        try:
            from ..config.loader import resolve_data_dir
            from ..secrets import SecretStore
            from ..storage.crypto import EmbeddingCipher

            cipher = EmbeddingCipher(SecretStore(resolve_data_dir(config, data_path)))
        except Exception:
            cipher = None
    return ClusterStore(database.engine, cipher=cipher)


def cmd_clusters_list(config, data_path, args) -> int:
    database = None
    try:
        database = _database(config, data_path)
        rows = _cluster_store(config, database, data_path).list(int(args.limit))
        payload = []
        for row in rows:
            payload.append(dict(row))
        if getattr(args, "json", False):
            print(json.dumps(payload, indent=2, default=str))
        else:
            if not payload:
                print("No unknown clusters.")
            for item in payload:
                print(
                    "%s\tvisits=%s\tevents=%s\tlast=%s"
                    % (
                        item["id"],
                        item.get("n_visits"),
                        item.get("event_count"),
                        item.get("last_seen"),
                    )
                )
        return 0
    except Exception as err:
        print("Vigil: could not list clusters: %s" % err, file=sys.stderr)
        return 1
    finally:
        if database is not None:
            database.close()


def cmd_clusters_merge(config, data_path, args) -> int:
    database = None
    try:
        database = _database(config, data_path)
        store = _cluster_store(config, database, data_path)
        merged = store.merge(args.source, args.target)
        AuditStore(database.engine).record(
            "clusters.merge",
            target=str(args.source),
            detail={"into": args.target, "source": "cli"},
            username="cli",
        )
        payload = {key: value for key, value in merged.items() if key != "centroid"}
        _emit(args, payload, "Merged cluster %d into %d." % (args.source, args.target))
        return 0
    except Exception as err:
        print("Vigil: could not merge clusters: %s" % err, file=sys.stderr)
        return 1
    finally:
        if database is not None:
            database.close()


def cmd_clusters_promote(config, data_path, args) -> int:
    database = None
    try:
        database = _database(config, data_path)
        clusters = _cluster_store(config, database, data_path)
        if clusters.get(args.cluster_id) is None:
            print(
                "Vigil: cluster %d does not exist." % args.cluster_id,
                file=sys.stderr,
            )
            return 1
        people = PeopleStore(database.engine)
        person_id = people.add(args.name, role=args.role)
        result = clusters.promote(args.cluster_id, person_id)
        AuditStore(database.engine).record(
            "clusters.promote",
            target=str(args.cluster_id),
            detail={"person_id": person_id, "name": args.name, "source": "cli"},
            username="cli",
        )
        payload = {"id": person_id, "name": args.name, **result}
        _emit(
            args,
            payload,
            "Promoted cluster %d to person %d: %s"
            % (args.cluster_id, person_id, args.name),
        )
        return 0
    except Exception as err:
        print("Vigil: could not promote cluster: %s" % err, file=sys.stderr)
        return 1
    finally:
        if database is not None:
            database.close()


def cmd_clusters_split(config, data_path, args) -> int:
    database = None
    try:
        database = _database(config, data_path)
        result = _cluster_store(config, database, data_path).split(
            args.cluster_id, list(args.event_ids)
        )
        _emit(
            args,
            result,
            "Split %d event(s) into cluster %d."
            % (result["events"], result["new_cluster_id"]),
        )
        return 0
    except Exception as err:
        print("Vigil: could not split cluster: %s" % err, file=sys.stderr)
        return 1
    finally:
        if database is not None:
            database.close()


def cmd_clusters_delete(config, data_path, args) -> int:
    if not args.yes:
        print("Vigil: refusing to delete a cluster without --yes.", file=sys.stderr)
        return 2
    database = None
    try:
        database = _database(config, data_path)
        result = _cluster_store(config, database, data_path).delete(
            args.cluster_id,
            delete_events=not bool(args.keep_events),
            delete_snapshots=bool(args.delete_snapshots),
        )
        root = snapshots_dir(config, Path(data_path) if data_path else None)
        for raw in result.get("snapshot_paths", []):
            path = resolve_under(root, raw)
            if path is not None and path.is_file():
                try:
                    path.unlink()
                except OSError:
                    pass
        AuditStore(database.engine).record(
            "clusters.delete",
            target=str(args.cluster_id),
            detail={"source": "cli", **{k: v for k, v in result.items() if k != "snapshot_paths"}},
            username="cli",
        )
        _emit(
            args,
            result,
            "Deleted cluster %d (%d event(s))."
            % (args.cluster_id, result.get("deleted_events", 0)),
        )
        return 0
    except Exception as err:
        print("Vigil: could not delete cluster: %s" % err, file=sys.stderr)
        return 1
    finally:
        if database is not None:
            database.close()


def dispatch_clusters(config, data_path, args) -> int:
    action = getattr(args, "clusters_command", None)
    if action == "list":
        return cmd_clusters_list(config, data_path, args)
    if action == "merge":
        return cmd_clusters_merge(config, data_path, args)
    if action == "promote":
        return cmd_clusters_promote(config, data_path, args)
    if action == "split":
        return cmd_clusters_split(config, data_path, args)
    if action == "delete":
        return cmd_clusters_delete(config, data_path, args)
    return 2
