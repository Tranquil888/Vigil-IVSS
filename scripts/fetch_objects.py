"""License- and hash-gated object detector download.

No object weights are bundled or downloaded by default. After auditing the
model and training-data licenses, pass an HTTPS URL and its SHA256 explicitly:

    python scripts/fetch_objects.py --dest models --url https://... \
        --sha256 <64 hex> --accept-license
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from vigil.model_manager import ModelError, ModelLicenseError, fetch_model  # noqa: E402


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dest", default="models")
    parser.add_argument("--model", default="ssd_mobilenet_v2")
    parser.add_argument("--url", required=True)
    parser.add_argument("--sha256", required=True)
    parser.add_argument("--accept-license", action="store_true")
    args = parser.parse_args(argv)
    try:
        result = fetch_model(
            args.model,
            Path(args.dest),
            accept_license=bool(args.accept_license),
            url=args.url,
            sha256=args.sha256,
        )
    except ModelLicenseError as err:
        print("Vigil: %s" % err, file=sys.stderr)
        return 2
    except (ModelError, OSError) as err:
        print("Vigil: %s" % err, file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
