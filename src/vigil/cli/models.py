"""Model manager CLI: list, verify, fetch, remove."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from ..model_manager import (
    ModelError,
    ModelLicenseError,
    fetch_model,
    list_models,
    remove_model,
    verify_model,
)
from ..paths import models_for


def _common_parent() -> argparse.ArgumentParser:
    parent = argparse.ArgumentParser(add_help=False)
    parent.add_argument("--config", default=argparse.SUPPRESS)
    parent.add_argument("--data-dir", dest="data_dir", default=argparse.SUPPRESS)
    return parent


def register_models_parser(subparsers, common_parent=None) -> None:
    common = common_parent or _common_parent()
    models = subparsers.add_parser(
        "models", parents=[common], help="manage audited model files"
    )
    msub = models.add_subparsers(dest="models_command", required=True)
    listing = msub.add_parser("list", parents=[common], help="list model status")
    listing.add_argument("--json", action="store_true")
    listing.add_argument("--models-dir", default=None)
    verify = msub.add_parser("verify", parents=[common], help="verify a model hash")
    verify.add_argument("name")
    verify.add_argument("--models-dir", default=None)
    verify.add_argument("--json", action="store_true")
    fetch = msub.add_parser("fetch", parents=[common], help="download a pinned model")
    fetch.add_argument("name")
    fetch.add_argument("--accept-license", action="store_true")
    fetch.add_argument("--url", default=None)
    fetch.add_argument("--sha256", default=None)
    fetch.add_argument("--models-dir", default=None)
    fetch.add_argument("--json", action="store_true")
    remove = msub.add_parser("remove", parents=[common], help="remove a model file")
    remove.add_argument("name")
    remove.add_argument("--models-dir", default=None)
    remove.add_argument("--json", action="store_true")


def _root(config, data_path, args) -> Path:
    if getattr(args, "models_dir", None):
        return Path(args.models_dir)
    return models_for(config, Path(data_path) if data_path else None)


def dispatch_models(config, data_path, args) -> int:
    action = getattr(args, "models_command", None)
    root = _root(config, data_path, args)
    try:
        if action == "list":
            items = list_models(root)
            if getattr(args, "json", False):
                print(json.dumps(items, indent=2))
            else:
                for item in items:
                    print(
                        "%s\t%s\t%s\t%s"
                        % (
                            item["name"],
                            "installed" if item["installed"] else "missing",
                            item["license"],
                            item["path"],
                        )
                    )
                    if item.get("notice"):
                        print("  %s" % item["notice"])
            return 0
        if action == "verify":
            result = verify_model(args.name, root)
            if getattr(args, "json", False):
                print(json.dumps(result, indent=2))
            else:
                print(
                    "%s: %s (%s)"
                    % (args.name, "OK" if result["ok"] else "FAILED", result.get("reason", ""))
                )
            return 0 if result["ok"] else 1
        if action == "fetch":
            result = fetch_model(
                args.name,
                root,
                accept_license=bool(args.accept_license),
                url=args.url,
                sha256=args.sha256,
            )
            if getattr(args, "json", False):
                print(json.dumps(result, indent=2))
            else:
                print("Installed %s at %s" % (args.name, result["path"]))
            return 0
        if action == "remove":
            result = remove_model(args.name, root)
            if getattr(args, "json", False):
                print(json.dumps(result, indent=2))
            else:
                print("Removed %s" % result["path"] if result["ok"] else "Model was not installed.")
            return 0 if result["ok"] else 1
    except ModelLicenseError as err:
        print("Vigil: %s" % err, file=sys.stderr)
        return 2
    except (ModelError, OSError) as err:
        print("Vigil: %s" % err, file=sys.stderr)
        return 1
    return 2
