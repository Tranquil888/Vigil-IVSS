#!/bin/sh
# Install Vigil as a headless systemd service on Debian or Ubuntu.
# Run as root from a checkout: sudo ./deploy/install_linux.sh
set -eu

SKIP_DLIB=0
SKIP_MODELS=0
INSIGHTFACE=0
ACCEPT_INSIGHTFACE_LICENSE=0
INSIGHTFACE_PACK=buffalo_s
while [ "$#" -gt 0 ]; do
    case "$1" in
        --skip-dlib) SKIP_DLIB=1 ;;
        --skip-models) SKIP_MODELS=1 ;;
        --insightface) INSIGHTFACE=1 ;;
        --accept-insightface-license) ACCEPT_INSIGHTFACE_LICENSE=1 ;;
        --insightface-pack)
            shift
            if [ "$#" -eq 0 ]; then
                echo "--insightface-pack requires buffalo_s, buffalo_sc, or buffalo_l." >&2
                exit 2
            fi
            INSIGHTFACE_PACK=$1
            ;;
        -h|--help)
            echo "Usage: sudo $0 [--skip-dlib] [--skip-models] [--insightface] [--accept-insightface-license] [--insightface-pack buffalo_s|buffalo_sc|buffalo_l]"
            exit 0
            ;;
        *)
            echo "Unknown option: $1" >&2
            exit 2
            ;;
    esac
    shift
done

case "$INSIGHTFACE_PACK" in
    buffalo_s|buffalo_sc|buffalo_l) ;;
    *)
        echo "Unknown InsightFace pack: $INSIGHTFACE_PACK" >&2
        exit 2
        ;;
esac

if [ "$INSIGHTFACE" -eq 1 ] && [ "$ACCEPT_INSIGHTFACE_LICENSE" -eq 0 ]; then
    echo "InsightFace pretrained model weights are for non-commercial research use only." >&2
    echo "They are not covered by Vigil's MIT license. Review docs/insightface.md and re-run with --accept-insightface-license to proceed." >&2
    exit 2
fi

if [ "$(id -u)" -ne 0 ]; then
    echo "Run this installer as root (for example with sudo)." >&2
    exit 1
fi

if ! command -v apt-get >/dev/null 2>&1; then
    echo "This installer supports Debian and Ubuntu (apt-get)." >&2
    exit 1
fi

ROOT=$(CDPATH= cd -P -- "$(dirname -- "$0")/.." && pwd)
VENV=/opt/vigil/.venv
PYTHON_BIN=python3
for candidate in python3.14 python3.13 python3.12 python3; do
    if command -v "$candidate" >/dev/null 2>&1; then
        PYTHON_BIN=$candidate
        break
    fi
done
if ! "$PYTHON_BIN" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 12) else 1)' >/dev/null 2>&1; then
    echo "Vigil requires Python 3.12-3.14. Install python3.12+ or use the Docker image." >&2
    exit 1
fi
STAGE=$(mktemp -d "${TMPDIR:-/tmp}/vigil-install.XXXXXX")
chmod 0700 "$STAGE"
trap 'rm -rf "$STAGE"' EXIT INT TERM

if [ ! -d "$ROOT" ] || [ -L "$ROOT" ] || find "$ROOT" -maxdepth 0 -xdev \( ! -user 0 -o -perm /022 -o -type l \) -print -quit | grep -q .; then
    echo "Refusing install: $ROOT must be a root-owned checkout without group/world-writable entries." >&2
    exit 1
fi
source_paths="pyproject.toml README.MD LICENSE THIRD_PARTY_LICENSES.md config.example.toml src scripts deploy"
for item in $source_paths; do
    target="$ROOT/$item"
    if [ ! -e "$target" ]; then
        echo "Refusing install: $ROOT is missing $item." >&2
        exit 1
    fi
    if [ -L "$target" ] || find "$target" -xdev \( ! -user 0 -o -perm /022 -o -type l \) -print -quit | grep -q .; then
        echo "Refusing install: $ROOT/$item contains symlinks, non-root-owned files, or group/world-writable entries." >&2
        echo "Use a root-owned checkout that only the installing admin can modify." >&2
        exit 1
    fi
done

apt-get update
if [ "$SKIP_DLIB" -eq 0 ]; then
    packages="ca-certificates python3 python3-venv python3-pip python3-dev build-essential cmake ffmpeg libopenblas-dev liblapack-dev"
else
    packages="ca-certificates python3 python3-venv python3-pip ffmpeg"
fi
DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends $packages

if ! id -u vigil >/dev/null 2>&1; then
    useradd --system --home-dir /var/lib/vigil --shell /usr/sbin/nologin vigil
fi

install -d -m 0750 /opt/vigil /etc/vigil /var/lib/vigil /var/lib/vigil/models

cp -a "$ROOT/pyproject.toml" "$ROOT/README.MD" "$ROOT/LICENSE" "$ROOT/THIRD_PARTY_LICENSES.md" \
    "$ROOT/config.example.toml" "$ROOT/src" "$ROOT/scripts" "$ROOT/deploy" "$STAGE/"
chown -R root:root "$STAGE"
chmod 0750 "$STAGE"
chmod -R o-rwx "$STAGE"

if [ ! -x "$VENV/bin/python" ]; then
    "$PYTHON_BIN" -m venv "$VENV"
fi
if ! "$VENV/bin/python" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 12) else 1)' >/dev/null 2>&1; then
    echo "Existing $VENV is older than Python 3.12; remove it or use the Docker image." >&2
    exit 1
fi
"$VENV/bin/python" -m pip install --upgrade pip
EXTRAS="[record,onnx,mqtt]"
if [ "$INSIGHTFACE" -eq 1 ]; then
    EXTRAS="[record,onnx,mqtt,insightface]"
fi
"$VENV/bin/python" -m pip install "${STAGE}${EXTRAS}"

if [ "$SKIP_DLIB" -eq 0 ]; then
    if ! DLIB_NO_GUI_SUPPORT=ON "$VENV/bin/python" -m pip install "dlib==20.0.1"; then
        echo "Warning: dlib did not build; Vigil will start in motion-only mode." >&2
    fi
fi

# The venv is root-owned and read-only to the service user; only the state
# directory belongs to vigil.
chown -R root:vigil /opt/vigil
find /opt/vigil -type f -exec chmod g-w,o-rwx {} +
find /opt/vigil -type d -exec chmod g-w,o-rwx {} +

chown -R vigil:vigil /var/lib/vigil
chmod 0750 /var/lib/vigil /var/lib/vigil/models
# Let the unprivileged service user read the staged downloader during install.
chgrp -R vigil "$STAGE"
chmod 0750 "$STAGE"
chmod -R g+rX "$STAGE"

if [ "$SKIP_MODELS" -eq 0 ]; then
    if ! runuser -u vigil -- "$VENV/bin/python" "$STAGE/scripts/fetch_models.py" --dest /var/lib/vigil/models; then
        echo "Warning: model download failed; Vigil will start in motion-only mode." >&2
    fi
    if [ "$INSIGHTFACE" -eq 1 ]; then
        if ! runuser -u vigil -- "$VENV/bin/python" "$STAGE/scripts/fetch_insightface.py" --dest /var/lib/vigil/models --pack "$INSIGHTFACE_PACK" --accept-license; then
            echo "Warning: InsightFace model download failed; dlib or motion-only mode remains available." >&2
        fi
    fi
fi

if [ ! -f /etc/vigil/config.toml ]; then
    install -m 0640 -g vigil "$STAGE/config.example.toml" /etc/vigil/config.toml
fi
chown root:vigil /etc/vigil /etc/vigil/config.toml
chmod 0750 /etc/vigil
chmod 0640 /etc/vigil/config.toml

install -m 0644 "$STAGE/deploy/systemd/vigil.service" /etc/systemd/system/vigil.service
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

if [ "$INSIGHTFACE" -eq 1 ]; then
    echo ""
    echo "Enable InsightFace in /etc/vigil/config.toml:"
    echo "  [face]"
    echo '  detector = "insightface"'
    echo "  insightface_model = \"$INSIGHTFACE_PACK\""
    echo "Model license notice: /var/lib/vigil/models/insightface/$INSIGHTFACE_PACK/MODEL.LICENSE.txt"
fi
