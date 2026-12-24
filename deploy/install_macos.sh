#!/bin/sh
# Experimental macOS (Apple Silicon primary) headless install for Vigil.
# Not a parity promise; see docs/platforms.md. Run from the repository root.
set -eu

ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
PYTHON=${PYTHON:-python3}
DATA_DIR=${VIGIL_DATA_DIR:-"$HOME/Library/Application Support/Vigil"}
CONFIG_DIR=${VIGIL_CONFIG_DIR:-"$HOME/Library/Application Support/Vigil"}

if ! "$PYTHON" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 12) else 1)' >/dev/null 2>&1; then
    echo "Vigil requires Python 3.12-3.14. Install a supported Python and set PYTHON=<path>." >&2
    exit 1
fi
cd "$ROOT"
"$PYTHON" -m venv .venv
./.venv/bin/python -m pip install --upgrade pip
./.venv/bin/python -m pip install -e ".[server,dev]"
mkdir -p "$CONFIG_DIR" "$DATA_DIR"
if [ ! -f "$CONFIG_DIR/config.toml" ]; then
    cp config.example.toml "$CONFIG_DIR/config.toml"
    chmod 600 "$CONFIG_DIR/config.toml"
fi
echo "Vigil installed for macOS (experimental)."
echo "Run: VIGIL_CONFIG='$CONFIG_DIR/config.toml' VIGIL_DATA_DIR='$DATA_DIR' .venv/bin/vigil setup"
echo "Then: .venv/bin/vigil serve"
echo "Install a launchd agent manually; see docs/platforms.md."
