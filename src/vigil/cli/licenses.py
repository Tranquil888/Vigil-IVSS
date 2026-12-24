"""License and SBOM CLI commands."""

from __future__ import annotations

import json
from pathlib import Path

from ..licenses import license_report, sbom, third_party_licenses_text, write_sbom


def register_licenses_parser(subparsers) -> None:
    subparsers.add_parser(
        "licenses", help="show third-party licenses and model notices"
    ).add_argument("--json", action="store_true", help="print JSON")
    sbom = subparsers.add_parser(
        "sbom", help="write a CycloneDX JSON software bill of materials"
    )
    sbom.add_argument("--output", default=None, help="output file (default stdout)")


def cmd_licenses(args) -> int:
    if getattr(args, "json", False):
        print(json.dumps(license_report(), indent=2))
    else:
        print(third_party_licenses_text())
    return 0


def cmd_sbom(args) -> int:
    output = getattr(args, "output", None)
    if output:
        target = write_sbom(Path(output))
        print("Wrote SBOM to %s." % target)
    else:
        print(json.dumps(sbom(), indent=2))
    return 0
