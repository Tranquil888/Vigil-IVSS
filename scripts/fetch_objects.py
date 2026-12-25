"""License- and hash-gated object detector download.

No object weights are bundled or downloaded by default. The audited permissive
NanoDet entry uses the URL and SHA256 pinned in the model registry:

    python scripts/fetch_objects.py --dest models \
        --model nanodet_plus_m_1_5x_416 --accept-license

For an un-audited entry, pass an HTTPS URL and its SHA256 explicitly after
reviewing the model and training-data licenses.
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
    parser.add_argument("--model", default="nanodet_plus_m_1_5x_416")
    parser.add_argument("--url", default="")
    parser.add_argument("--sha256", default="")
    parser.add_argument("--accept-license", action="store_true")
    args = parser.parse_args(argv)
    try:
        result = fetch_model(
            args.model,
            Path(args.dest),
            accept_license=bool(args.accept_license),
            url=args.url or None,
            sha256=args.sha256 or None,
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
