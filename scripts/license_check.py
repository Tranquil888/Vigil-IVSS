"""Verify that the license inventory and release bundle are complete.

Run in CI and before packaging:

    python scripts/license_check.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Dict, List

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from vigil.licenses import (  # noqa: E402
    component_names,
    license_report,
    model_notices,
)


def check(root: Path = ROOT) -> Dict[str, object]:
    errors: List[str] = []
    bundle_path = Path(root) / "THIRD_PARTY_LICENSES.md"
    if not bundle_path.is_file():
        errors.append("THIRD_PARTY_LICENSES.md is missing")
        bundle = ""
    else:
        bundle = bundle_path.read_text(encoding="utf-8")
    report = license_report()
    for component in report["components"]:
        if not component.get("name") or not component.get("license") or not component.get("source"):
            errors.append("component is missing license metadata: %r" % component)
        if component["name"] != "vigil" and component["name"] not in bundle:
            errors.append("bundle does not mention component %s" % component["name"])
    for model in model_notices():
        if not model.get("license") or not model.get("source"):
            errors.append("model notice is incomplete: %r" % model)
        if model["file"] not in bundle:
            errors.append("bundle does not mention model %s" % model["file"])
    for phrase in (
        "NOT LEGAL ADVICE",
        "MIT",
        "LGPL",
        "FFmpeg",
        "non-commercial",
        "shape_predictor_5",
        "CC0",
    ):
        if phrase.lower() not in bundle.lower():
            errors.append("bundle missing required notice phrase: %s" % phrase)
    return {
        "ok": not errors,
        "errors": errors,
        "components": sorted(component_names()),
        "models": [item["file"] for item in model_notices()],
    }


def main() -> int:
    result = check()
    if "--json" in sys.argv:
        print(json.dumps(result, indent=2))
    elif result["ok"]:
        print(
            "License inventory OK: %d components, %d model notices."
            % (len(result["components"]), len(result["models"]))
        )
    else:
        for error in result["errors"]:
            print("License check failed: %s" % error, file=sys.stderr)
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
