"""Console entry point for the frozen ``vigil-cli`` executable."""

from __future__ import annotations

import sys

from vigil.cli import main

if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
