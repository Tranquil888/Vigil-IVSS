"""Write a CycloneDX JSON SBOM for the Vigil license inventory."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from vigil.licenses import write_sbom  # noqa: E402


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output",
        default=str(ROOT / "dist" / "vigil.sbom.cdx.json"),
        help="destination SBOM file",
    )
    args = parser.parse_args(argv)
    target = write_sbom(Path(args.output))
    print("Wrote SBOM to %s" % target)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
