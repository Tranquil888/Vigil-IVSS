#!/bin/sh
# Install Vigil as a headless systemd service on Debian or Ubuntu.
# Run as root from a checkout: sudo ./deploy/install_linux.sh
set -eu

SKIP_DLIB=0
SKIP_MODELS=0
for arg in "$@"; do
    case "$arg" in
        --skip-dlib) SKIP_DLIB=1 ;;
        --skip-models) SKIP_MODELS=1 ;;
        -h|--help)
            echo "Usage: sudo $0 [--skip-dlib] [--skip-models]"
            exit 0
            ;;
        *)
            echo "Unknown option: $arg" >&2
            exit 2
            ;;
    esac
done

if [ "$(id -u)" -ne 0 ]; then
    echo "Run this installer as root (for example with sudo)." >&2
    exit 1
fi

if ! command -v apt-get >/dev/null 2>&1; then
    echo "This installer supports Debian and Ubuntu (apt-get)." >&2
    exit 1
fi

ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
VENV=/opt/vigil/.venv

apt-get update
if [ "$SKIP_DLIB" -eq 0 ]; then
    packages="ca-certificates python3 python3-venv python3-pip python3-dev build-essential cmake libopenblas-dev liblapack-dev"
else
    packages="ca-certificates python3 python3-venv python3-pip"
fi
DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends $packages

if ! id -u vigil >/dev/null 2>&1; then
    useradd --system --home-dir /var/lib/vigil --shell /usr/sbin/nologin vigil
fi

install -d -m 0750 /opt/vigil /etc/vigil /var/lib/vigil /var/lib/vigil/models

if [ ! -x "$VENV/bin/python" ]; then
    python3 -m venv "$VENV"
fi
"$VENV/bin/python" -m pip install --upgrade pip
"$VENV/bin/python" -m pip install "$ROOT"

if [ "$SKIP_DLIB" -eq 0 ]; then
    if ! DLIB_NO_GUI_SUPPORT=ON "$VENV/bin/python" -m pip install "dlib==20.0.1"; then
        echo "Warning: dlib did not build; Vigil will start in motion-only mode." >&2
    fi
fi
if [ "$SKIP_MODELS" -eq 0 ]; then
    if ! "$VENV/bin/python" "$ROOT/scripts/fetch_models.py" --dest /var/lib/vigil/models; then
        echo "Warning: model download failed; Vigil will start in motion-only mode." >&2
    fi
fi

if [ ! -f /etc/vigil/config.toml ]; then
    install -m 0640 -g vigil "$ROOT/config.example.toml" /etc/vigil/config.toml
fi
chown root:vigil /etc/vigil /etc/vigil/config.toml
chmod 0750 /etc/vigil
chmod 0640 /etc/vigil/config.toml

install -m 0644 "$ROOT/deploy/systemd/vigil.service" /etc/systemd/system/vigil.service
chown -R vigil:vigil /opt/vigil /var/lib/vigil
systemctl daemon-reload

cat <<EOF
Vigil is installed for headless systemd use.

Next steps:
  1. Edit /etc/vigil/config.toml and add your cameras.
  2. Validate as the service user:
     runuser -u vigil -- $VENV/bin/vigil config validate --config /etc/vigil/config.toml
  3. Start:     systemctl enable --now vigil
  4. Logs:      journalctl -u vigil -f
  5. Reload:    systemctl reload vigil

Run management commands as the service user (for example with sudo -u vigil or
runuser -u vigil) so secrets and the database stay owned by vigil. Running them
as root creates root-owned files that the service cannot read or write.
EOF
