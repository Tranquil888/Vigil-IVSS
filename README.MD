<div align="center">

<p>
  <img src="docs/images/vigil-emblem.png" alt="Vigil emblem" width="104" height="104">
</p>
<p>
  <img src="docs/images/vigil-wordmark.png" alt="Vigil" width="264">
</p>

<p><strong>Local camera surveillance with face recognition that keeps the live view responsive.</strong></p>

<p>
  <img alt="Version 3.3.2" src="https://img.shields.io/badge/version-3.3.2-7CC79A?style=flat-square&labelColor=141414">
  <img alt="Python 3.12 to 3.14" src="https://img.shields.io/badge/python-3.12%20%7C%203.13%20%7C%203.14-2E2E2E?style=flat-square&labelColor=141414">
  <img alt="Windows and Linux" src="https://img.shields.io/badge/platform-Windows%20%7C%20Linux-2E2E2E?style=flat-square&labelColor=141414">
  <a href="LICENSE"><img alt="MIT License" src="https://img.shields.io/badge/license-MIT-7CC79A?style=flat-square&labelColor=141414"></a>
</p>

<p>
  <a href="#highlights">Highlights</a> ·
  <a href="#screenshots">Screenshots</a> ·
  <a href="#quick-start">Quick start</a> ·
  <a href="#documentation">Documentation</a> ·
  <a href="CONTRIBUTING.md">Contributing</a> ·
  <a href="SECURITY.md">Security</a>
</p>

</div>

Vigil is a local-first NVR for one machine: live camera monitoring, recording and playback, face recognition, event review and alerts. Everything runs locally—no cloud account, telemetry or cloud service; outbound calls are limited to explicit model downloads and notification channels you configure.

Version 3.3.2 refreshes the Frigate-style desktop and web UI with a neutral graphite theme, off-white primary actions, crisp grid lines, tighter spacing and the Vigil emblem/wordmark. The 3.3.x line includes first-run setup, local web launch, stream-copy recording, face/object recognition, zones and rules, license-gated models, WebSocket-tunneled go2rtc restream with MJPEG fallback, TOTP/2FA and browser E2E. The Windows bundle ships CPU dlib, excludes Pillow and bundles no model weights. See [CHANGELOG.md](CHANGELOG.md) and [docs/releases/3.3.2.md](docs/releases/3.3.2.md).

## Highlights

- Local-first desktop and web NVR with a Frigate-style shell: live grid, playback timeline, event gallery, people, cameras, zones/rules canvas, notifications, models, settings, first-run wizard and local web launch.
- Per-camera FFmpeg/PyAV stream-copy recording with motion/event gating, retention, quotas, clip export and face redaction.
- Face recognition with dlib or optional InsightFace, tracklet voting, unknown-visitor grouping and calibration tools.
- Optional ONNX object detection with zones and enter/leave/loiter/line/count rules.
- ONVIF discovery, profiles and PTZ; RTSP/HTTP/file/webcam sources and substream selection.
- SMTP, webhook/HMAC, MQTT, ntfy and Telegram notifications with routing, cooldowns and delivery logs.
- Local auth/RBAC, TOTP/2FA, API keys, CSRF, audit logging and loopback-safe defaults.
- Headless Linux/systemd, Docker/Compose and Windows desktop, portable and installer builds.
- SQLite WAL storage, platform secret vaults, diagnostics and `vigil doctor --json`.
- Python 3.12-3.14; no bundled model weights or NVIDIA runtime DLLs by default.

## Screenshots

The feeds are sample clips played from `data/live-videos/`. The person labels shown are demo labels, not real identities.

![Live page with four cameras and recognition overlays](docs/images/live-grid.jpg)

Four cameras on the Desktop Live page. Each tile paints from its own last-frame slot while the inference worker names people in view; the demo shows both Unknown and Resident overlays.

![Events page](docs/images/events.png)

Events keeps one row per visit with camera, type, person, and score, with real snapshot cards for review and export.

![People page](docs/images/people.png)

People stores enrolled profiles, photos, role flags and unknown-visitor clusters for review and promotion.

![Models page](docs/images/models.png)

Models lists the local verifier status and requires explicit license acceptance before any model download or re-fetch.

## Quick start

Requirements: Windows 10/11, or a headless Ubuntu 22.04/24.04/26.04 or Debian 12/13 server (x86_64 or arm64 Docker). Python **3.12, 3.13 or 3.14** (3.9/3.10 are no longer supported; 2.3.0 was the last release advertising 3.9). A webcam, RTSP/ONVIF stream, or video file. An NVIDIA GPU is optional.

### Easiest start: Windows desktop app (includes web UI)

1. Download and run `Vigil-3.3.2-setup.exe` from the release page (or extract
   `Vigil-portable-3.3.2.zip` and run `Vigil\Vigil.exe`).
2. On first launch, fill in the **Welcome to Vigil** dialog: choose the admin
   password, leave "Start the local Web UI" and "Enable continuous recording"
   checked, and leave biometric face recognition off unless you have a lawful
   basis and models installed. Click **Start Vigil**.
3. The desktop app opens in the Frigate-style shell. Use **Open Web UI** in the
   top bar (or the Start-menu **Vigil (Web UI + Desktop)** shortcut) to open
   `http://127.0.0.1:8080` in your browser. The desktop app keeps the web server
   running; closing the app to the tray keeps both available.

The installer is unsigned, so SmartScreen may warn. No model weights are
bundled; fetch models later from **Models** or the CLI when you want face/object
recognition. The desktop app also runs from source:

```powershell
.\scripts\setup_env.ps1
.\.venv\Scripts\vigil-gui.exe
```

### Easiest start from source: headless web UI

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[gui,dev,record,onnx,mqtt]"
.\.venv\Scripts\python.exe -m vigil setup
.\.venv\Scripts\vigil.exe serve --config "$env:APPDATA\Vigil\config.toml"
```

`vigil setup` prompts for the admin password (stars are shown in the terminal;
`--password` is available for automation), enables the local web server on
loopback and keeps biometric face recognition **off** unless you explicitly
opt in. Open `http://127.0.0.1:8080` to add a camera, record, play back, review
events and people, edit settings and export clips. `vigil serve` is Qt-free.

### Desktop on Windows

```powershell
.\scripts\setup_env.ps1
.\.venv\Scripts\python.exe -m vigil.app
```

The first launch opens the same first-run wizard as the packaged app; no CLI
setup is required. The setup script creates `.venv`, installs the project with
`gui` and `dev` extras, and downloads the dlib model files (5-point landmark
preferred). Pass `-SkipModels` if you manage models yourself. To include the
optional InsightFace backend and its
`buffalo_s` pack, accept the non-commercial InsightFace model terms explicitly:

```powershell
.\scripts\setup_env.ps1 -WithInsightFace -AcceptInsightFaceLicense
```

Use `-InsightFacePack buffalo_sc` for the smallest download or `buffalo_l` for
the highest-accuracy pack. Without `-AcceptInsightFaceLicense` the script shows
the notice and asks you to type `YES`.

`dlib` is installed separately because wheel availability varies. On NVIDIA
GPUs install the InsightFace extra and replace CPU ONNX Runtime with
`onnxruntime-gpu` (matching CUDA/cuDNN runtime DLLs on `PATH`):

```powershell
.\.venv\Scripts\python.exe -m pip install dlib
.\.venv\Scripts\python.exe -m pip install -e ".[insightface]"
.\.venv\Scripts\python.exe scripts\fetch_insightface.py --dest "$env:LOCALAPPDATA\Vigil\models" --pack buffalo_s --accept-license
```

Set `face.detector = "insightface"` in Settings or `config.toml` to use it.
The fetch script writes the model license notice next to the pack as
`MODEL.LICENSE.txt`; `--show-license` prints the terms without downloading.
See [docs/insightface.md](docs/insightface.md) for model choice, provider
settings, thresholds, license terms, and measured accuracy/performance.

Manual install:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[gui,dev,record,onnx,mqtt]"
.\.venv\Scripts\python.exe scripts\fetch_models.py --dest "$env:LOCALAPPDATA\Vigil\models"
.\.venv\Scripts\vigil-gui.exe
```

The headless server install, systemd unit, CLI commands, Docker images and Linux compatibility table are in [docs/linux-server.md](docs/linux-server.md). On a server, run `vigil serve`, `vigil doctor --json`, `vigil config validate`, `vigil licenses --json`, and management commands such as `vigil roles ...`, `vigil people ...` (including `people export`, `people calibration` and privacy `people delete --delete-events --delete-snapshots --yes`), `vigil events delete ...`, `vigil clusters ...`, `vigil backup list/create/verify/restore`, and `vigil models list/verify/fetch`.

Docker (non-root, loopback port by default):

```powershell
docker compose up --build -d
# First run: create the admin interactively (or set VIGIL_SETUP_TOKEN and use /setup)
docker compose run --rm vigil vigil setup --config /config/config.toml
# open http://127.0.0.1:8080; volumes ./config ./data ./media
```

Data and configuration live outside the repository:

| Path | Contents |
|---|---|
| `%APPDATA%\Vigil\config.toml` | Configuration written by Settings (schema 2 TOML) |
| `%LOCALAPPDATA%\Vigil\vigil.db` | SQLite events, people, embeddings, clusters, recordings index, users, sessions, API keys, audit |
| `%LOCALAPPDATA%\Vigil\models\` | dlib model files and optional `insightface\<pack>\` models |
| `%LOCALAPPDATA%\Vigil\snapshots\` | Event snapshots |
| `%LOCALAPPDATA%\Vigil\recordings\` | Recording segments (configurable `record.dir`) |
| `%LOCALAPPDATA%\Vigil\backups\` | SQLite backups |
| `%LOCALAPPDATA%\Vigil\cache\segments\` | In-progress recording cache |

Set `VIGIL_CONFIG` to choose another config file and `VIGIL_DATA_DIR` to move the data directory. On Linux the defaults follow XDG paths. See [docs/linux-server.md](docs/linux-server.md) and [docs/architecture.md](docs/architecture.md).

## Documentation

View the documentation at [docs/](docs/README.md).

## Development

Full developer setup, invariants, provider/Docker/CI commands, release steps
and continuation backlog: [docs/development.md](docs/development.md).

```powershell
$env:QT_QPA_PLATFORM = "offscreen"
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe tools\core_benchmark.py
.\.venv\Scripts\python.exe tools\scale_benchmark.py --cameras 2 --seconds 5 --json
.\.venv\Scripts\python.exe scripts\license_check.py
.\.venv\Scripts\python.exe scripts\generate_sbom.py --output dist\vigil.sbom.cdx.json
```

The test suite covers configuration v2, queues, SQLite v7 storage (TOTP/2FA columns and recovery codes), capture backoff, motion zones, tracking, decisions, unknown grouping, recording/storage/clip export, ONVIF, web auth/RBAC/CSRF/media ranges, notifications, objects/rules, batch embeddings, privacy/DSR, the pipeline, GUI pages, live config apply, and the display latency invariant. GUI tests use `QT_QPA_PLATFORM=offscreen` when no display is present. Recordings use system FFmpeg/PyAV stream copy when available and fall back to OpenCV re-encode with explicit status; no FFmpeg/PyAV is required to run the core app. See [CONTRIBUTING.md](CONTRIBUTING.md) for setup, checks, and pull request guidelines.

Security: the web server binds loopback by default; keep it behind a TLS reverse proxy before LAN exposure. Secrets are stored in the platform vault; API responses and UI exclude passwords/tokens/embeddings. See [SECURITY.md](SECURITY.md) for the threat model.

Build a local bundle:

```powershell
.\scripts\build_cpu.ps1
.\scripts\build_portable.ps1 -Version 3.3.2
.\scripts\build_installer.ps1 -Version 3.3.2
.\scripts\release_check.ps1 -BundlePath dist\Vigil -Seconds 8
```

The installer script requires Inno Setup 6. Release checks and packaging notes are in [docs/packaging.md](docs/packaging.md); the full release/CI workflow is in [docs/development.md](docs/development.md).

## Community and security

- [Code of Conduct](CODE_OF_CONDUCT.md)
- [Contributing](CONTRIBUTING.md)
- [Security Policy](SECURITY.md)
- [Accessibility](ACCESSIBILITY.md)
- [License](LICENSE) (MIT)

The dlib model files are downloaded from dlib.net and are not redistributed
in this repository. The optional InsightFace model packs are downloaded from the
official InsightFace release and are not redistributed either; InsightFace
pretrained weights are for non-commercial research use only. Check the terms
of both model sources before commercial use.
