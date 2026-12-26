# Running Vigil on Linux servers (Ubuntu / Debian)

Vigil runs headless on Ubuntu and Debian with no Qt, no desktop session, and
no tray. The same `AppContext`, workers, SQLite schema, and diagnostics are
used as in the desktop application; only the host changes. The CLI manages
configuration validation, encrypted camera secrets, people, events, and the
service lifecycle.

## Compatibility (26 December 2026, Vigil 3.3.2)

Vigil 3.3.2 requires Python 3.12-3.14. The native systemd installer selects
`python3.14`/`python3.13`/`python3.12` when available and refuses an older
interpreter with a clear message; the Docker image always ships Python 3.12
regardless of host distribution.

| Target | Native Python | glibc | Status |
|---|---:|---:|---|
| Ubuntu 22.04 jammy | 3.10 (too old) | 2.35 | Docker image supported; native installer requires user-installed Python 3.12+ |
| Ubuntu 24.04 noble | 3.12 | 2.39 | Native installer / CI |
| Ubuntu 26.04 resolute | 3.14 | 2.43 | Native installer / CI |
| Debian 12 bookworm | 3.11 (too old) | 2.36 | Docker image supported; native installer requires user-installed Python 3.12+ |
| Debian 13 trixie | 3.13 | 2.41 | Native installer / CI |

Base/server dependencies are `opencv-python-headless>=4.9,<6`, `numpy>=1.26,<3`
(NumPy 2.x on Python 3.13+), `pydantic>=2.7`, `SQLAlchemy>=2.0`,
`tomlkit>=0.12`, `psutil>=5.9`, and `cryptography>=50,<52`. PySide6 is only in the
`gui` extra; the local web/API uses the Python standard library.

The installer and the default Docker image include Debian's `ffmpeg` package
and install `.[record,onnx,mqtt]` (PyAV, ONNX Runtime CPU and paho-mqtt). That
gives fresh installs H.264 stream-copy recording, browser-playable MP4s and
model fetching without a second setup step; the loose `av` package is still an
optional extra for source installs. No model weights are bundled.

`dlib` is not on PyPI as a Linux wheel. The installer builds dlib 20.0.1 from
source with `DLIB_NO_GUI_SUPPORT=ON`; it needs a C++17 compiler, CMake,
OpenBLAS/LAPACK, and Python headers. The API checks in the CI workflow also
run without dlib (motion-only mode). Debian/Ubuntu's packaged dlib is the C++
library, not the Python module. Conda-forge provides dlib 20.0.1 CPU and CUDA
builds for Python 3.12-3.14 on linux-64 and linux-aarch64 if you prefer a
conda environment, including for CUDA.

The systemd unit uses only directives available in the target systemd
versions (Debian 12 252+, Ubuntu 22.04 249+, newer releases are newer).

## Quick install with systemd

From a checkout on the server, as root:

```sh
sudo ./deploy/install_linux.sh
```

The script installs apt prerequisites, creates the `vigil` system user and
`/opt/vigil/.venv`, installs the headless project (never PySide6), attempts a
CPU dlib build, downloads the three models into `/var/lib/vigil/models`,
installs `/etc/vigil/config.toml` from `config.example.toml` when absent, and
installs `/etc/systemd/system/vigil.service`. It skips dlib or models with
`--skip-dlib` / `--skip-models`; a failed download or build only warns, so the
service can start in motion-only mode. It does not enable the service until
you have edited the config.

For the optional InsightFace backend, pass the opt-in flags (review
[docs/insightface.md](insightface.md) first):

```sh
sudo ./deploy/install_linux.sh --insightface --accept-insightface-license --insightface-pack buffalo_sc
```

This installs the `insightface` extra (CPU ONNX Runtime) and writes the pack
plus `MODEL.LICENSE.txt` under `/var/lib/vigil/models/insightface/<pack>/`.
The installer prints the matching `[face]` settings. For GPU inference in that
virtualenv, replace `onnxruntime` with `onnxruntime-gpu` and provide matching
CUDA/cuDNN/CUFFT runtime libraries; otherwise the backend reports CPU fallback.
The InsightFace pretrained weights are non-commercial research only; Vigil's
MIT license does not cover them.

Before installing, the script refuses a non-root-owned checkout or a checkout
containing symlinks or group/world-writable source entries, copies an
allowlisted snapshot into a root-owned staging directory, runs the model
downloader as `vigil`, and keeps `/opt/vigil` root-owned and non-writable by
the service. The service unit
applies `UMask=0077`, empty capability bounding sets, and kernel/control-group
protections. See `SECURITY.md` for the security model and reporting process.

The installed example configuration enables the loopback web UI but keeps
`[face] detector = "none"` (biometric processing off) until you explicitly
choose a backend after reviewing [docs/compliance](compliance/README.md).

```sh
sudo nano /etc/vigil/config.toml
sudo -u vigil /opt/vigil/.venv/bin/vigil config validate --config /etc/vigil/config.toml
sudo systemctl enable --now vigil
systemctl status vigil
journalctl -u vigil -f
```

Run CLI management commands as the `vigil` service user, for example with
`sudo -u vigil` (or `runuser -u vigil --` from a root shell). Running them as
root creates root-owned files in `/var/lib/vigil` and can leave the service
unable to read secrets or write the database/photos.

Reload after editing config (including camera changes):

```sh
sudo systemctl reload vigil
# equivalent to: sudo kill -HUP $(systemctl show -p MainPID --value vigil)
```

Stop or restart with `sudo systemctl stop vigil` / `restart`. SIGTERM closes
capture, inference, the notifier, and the database writer in order.

### Manual virtualenv install

```sh
sudo apt-get update
sudo apt-get install -y --no-install-recommends \
  ca-certificates python3 python3-venv python3-pip python3-dev \
  build-essential cmake libopenblas-dev liblapack-dev
sudo useradd --system --home-dir /var/lib/vigil --shell /usr/sbin/nologin vigil
sudo install -d -m 0750 /opt/vigil /var/lib/vigil /var/lib/vigil/models
sudo python3 -m venv /opt/vigil/.venv
sudo /opt/vigil/.venv/bin/python -m pip install --upgrade pip
sudo /opt/vigil/.venv/bin/python -m pip install .
sudo DLIB_NO_GUI_SUPPORT=ON /opt/vigil/.venv/bin/python -m pip install "dlib==20.0.1"
sudo /opt/vigil/.venv/bin/python scripts/fetch_models.py --dest /var/lib/vigil/models
sudo chown -R root:vigil /opt/vigil
sudo chown -R vigil:vigil /var/lib/vigil
```

The model fetch pins SHA256 hashes and decompressed sizes, so a tampered or
corrupt download is rejected instead of installed.

Create `/etc/vigil/config.toml` from `config.example.toml` and set ownership
`root:vigil` mode `0640`, `/etc/vigil` mode `0750`, and `/var/lib/vigil`
owned by `vigil:vigil` mode `0750`. For CUDA, use a dlib build compiled with
CUDA/cuDNN (conda-forge has CUDA 12.9/13.0 builds); CPU-only dlib runs HOG
detection and the ResNet embedder on CPU.

## Configuration and secrets

On POSIX the default paths are:

- Config: `${XDG_CONFIG_HOME:-$HOME/.config}/vigil/config.toml`
- Data: `${XDG_DATA_HOME:-$HOME/.local/share}/vigil/` (a legacy `~/.vigil`
  directory is used if the XDG directory does not exist yet)

The systemd unit overrides these with `/etc/vigil/config.toml` and
`/var/lib/vigil`. `VIGIL_CONFIG`, `VIGIL_DATA_DIR`, `storage.data_dir`, and
CLI `--config`/`--data-dir` still override as before.

Camera URLs containing credentials should not sit in the TOML file. Store
them in the encrypted store (Fernet on Linux, `secrets.key` and
`secrets.json` mode 0600):

```sh
# Run management commands as the service user so files in /var/lib/vigil stay
# owned by vigil. Running them as root creates root-owned files and can break
# secret decryption and database writes by the service.
V="sudo -u vigil /opt/vigil/.venv/bin/vigil"
C="--config /etc/vigil/config.toml --data-dir /var/lib/vigil"

# Put the URL in stdin so it is not in shell history:
printf '%s\n' 'rtsp://user:pass@host/stream' | \
  $V secrets set front --stdin $C
# In config.toml set the camera source to "vault":
# [[cameras]]
# id = "front"
# name = "Front door"
# source = "vault"
$V secrets list $C
$V config validate $C
sudo systemctl reload vigil
```

From a root shell without `sudo`, use
`runuser -u vigil -- /opt/vigil/.venv/bin/vigil ...` instead.

The secret commands print camera ids only, never values. `--url` is not
accepted: `secrets set` requires `--stdin` so credentials never appear in process
arguments or shell history. `secrets delete CAMERA_ID` removes a stored entry.

## CLI management without a GUI

All commands accept `--config PATH` and `--data-dir PATH`, and use the `vigil`
entry point from the venv. Paths below assume the systemd install; replace
with your own venv/config/data paths otherwise.

```sh
# Run as the service user (sudo -u vigil, or runuser -u vigil -- as root).
V="sudo -u vigil /opt/vigil/.venv/bin/vigil"
C="--config /etc/vigil/config.toml --data-dir /var/lib/vigil"

$V config validate $C
$V doctor --json $C
$V serve $C                 # foreground; systemd uses this as ExecStart

# People and photos
$V people add "Ann" --role resident --alias "Annie" --photo /path/ann.jpg $C
$V people list --json $C
$V people import 1 /path/second.jpg $C
$V people update 1 --watchlist --threshold 0.22 $C
$V people rebuild --json $C
$V people delete 1 --yes $C

# Event log
$V events list --limit 50 --since-hours 24 $C
$V events list --camera front --type stranger --json $C
$V events export --output /tmp/events.csv --format csv $C
```

People commands build a temporary `AppContext` without starting workers; if
dlib or the models are missing, importing a photo still stores the photo and
reports the missing backend. `events list/export` and `people list` read
SQLite directly. `vigil doctor --json` prints the same diagnostics report as
the desktop Diagnostics page (paths, models, backend, counts, threads,
queues). Set `VIGIL_LOG_STDERR=1` to also send rotating JSON logs to stderr;
the unit sets it so `journalctl -u vigil` shows logs as well as
`/var/lib/vigil/logs/vigil.log`.

## systemd unit notes

`deploy/systemd/vigil.service` runs `/opt/vigil/.venv/bin/vigil serve` as
`vigil:vigil` with `StateDirectory=vigil` and
`ConfigurationDirectory=vigil`. It hardens with `NoNewPrivileges=yes`,
`PrivateTmp=yes`, `ProtectSystem=strict`, and `ProtectHome=read-only`.
It deliberately does **not** set `PrivateDevices=yes` so `/dev/video*`
cameras remain accessible. Local V4L2 cameras need the `video` group; remove
`SupplementaryGroups=video` if the group is absent or you use RTSP/file
sources only. Local video playlists under `/home` are readable because of
`ProtectHome=read-only`; if your media lives elsewhere adjust the unit.

## Optional desktop GUI on Ubuntu / Debian

Servers should not install Qt. On an Ubuntu/Debian desktop with a display:

```sh
sudo apt-get install -y --no-install-recommends \
  libegl1 libgl1 libxkbcommon0 libdbus-1-3 libfontconfig1 libxcb-cursor0 \
  libx11-xcb1 libglib2.0-0
python3 -m venv ~/.venv-vigil
~/.venv-vigil/bin/python -m pip install --upgrade pip
~/.venv-vigil/bin/python -m pip install ".[gui]"
~/.venv-vigil/bin/vigil-gui
# or: ~/.venv-vigil/bin/vigil gui
```

`pip install ".[gui]"` resolves PySide6 6.12.1 on Ubuntu 24.04/26.04 and
Debian 13 amd64/arm64; on Ubuntu 22.04 / Debian 12 arm64 it resolves PySide6
6.8.0.2, which still satisfies `PySide6-Essentials>=6.7`.

## Verification

The verified compatibility table above is the support boundary. See
[development.md](development.md) for local/CI verification commands and the
remaining T1-T4 reference-hardware backlogs. CI
(`.github/workflows/ci.yml`) runs:

- Windows GUI and full suite on Python 3.12, 3.13 and 3.14.
- Headless Python 3.12+ distro containers (Ubuntu 24.04/26.04, Debian 13) on
  amd64 and arm64 with non-GUI tests, Qt-absence assertions, and CLI/server
  SIGTERM/SIGHUP smoke checks.
- A CPU-only dlib build and backend import check on Ubuntu 24.04.
- Optional GUI offscreen tests on Ubuntu 24.04.

The root installer has been exercised on Ubuntu 24.04 through install, start,
SIGHUP reload, service-user CLI management, stop, and disable, including
ownership and private runtime-state checks. RTSP ingest was verified locally
with MediaMTX and FFmpeg, and dlib 20.0.1 built CPU-only on Ubuntu 24.04 and
imported as `dlib_hog`. The clean-VM Windows run and physical 1080p camera
run remain manual release checks.

## Optional go2rtc WebRTC/MSE sidecar

MJPEG live view works with no sidecar. For optional WebRTC/MSE, fetch a
pinned MIT-licensed go2rtc binary explicitly (never at runtime):

```sh
python scripts/fetch_go2rtc.py --dest bin --platform linux --accept-license
```

Set `[restream] enabled = true` and `binary = "/opt/vigil/bin/go2rtc"`.
go2rtc API/RTSP bind loopback only. Remote browsers open Vigil's authenticated
same-origin `/restream/<camera>/stream.html`, which relays HTTP and WebSocket
signaling (`api/ws`) to loopback go2rtc; MJPEG remains the fallback. WebRTC
media also needs UDP/TCP `webrtc_port` reachable between browser and server:
set `restream.public_host` to bind the go2rtc WebRTC listener externally and
advertise that host as an ICE candidate, or port-forward the WebRTC port.
