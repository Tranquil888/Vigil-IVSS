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

Vigil watches cameras on one machine, recognizes people you have enrolled, records and plays back footage, logs what happened, and keeps the live grid responsive while it runs. Everything runs locally. There is no cloud account, no telemetry and no cloud service; the only outbound network calls are explicit model downloads and notification channels you configure.

Version 3.3.2 is a UI, branding and release-hardening refresh on top of the
"batteries-included NVR" 3.3.1 release. The Frigate-style desktop app and web
UI now use a neutral graphite palette with off-white primary buttons, crisp
whitish divider/grid lines, 4px-based spacing and tighter radii, quiet
focus/pressed feedback and the red-and-cream Vigil eagle emblem/wordmark across
the desktop rail, web chrome, first-run wizard, application/tray icons and
release docs. The earlier 3.3.x release set remains: first-run wizard, local
Web UI launch, gated stream-copy recording, camera/people/users/settings/
notifications/models/zones-rules flows, license-gated model fetching,
authenticated same-origin restream with HTTP **and WebSocket** tunneling for
go2rtc signaling and MJPEG fallback, per-user TOTP/2FA with schema v7
pre-migration backup, `api.allowed_hosts` hardening, FFmpeg hardware-decode
source/probe, object tracking, ONVIF WS-Security, and Playwright browser E2E
plus visual review. The 3.3.2 Windows bundle ships CPU dlib and excludes the
optional Pillow package (unfixed CVE-2026-137940) from the artifact. The 3.2.0
security/performance hardening and 3.1 NVR/API feature set remain.
See [CHANGELOG.md](CHANGELOG.md), [docs/releases/3.3.2.md](docs/releases/3.3.2.md),
[docs/releases/3.3.1.md](docs/releases/3.3.1.md),
[docs/capability-matrix.md](docs/capability-matrix.md),
[docs/compliance](docs/compliance/README.md), [docs/benchmarks.md](docs/benchmarks.md)
and the honest **remaining gaps / non-claims** in
[docs/capability-matrix.md](docs/capability-matrix.md).

## Highlights

- Desktop and web UI with a Frigate-style slim icon rail, top bar, rounded snapshot/event cards, live tiles, playback timeline, zones/rules canvas editor, cameras/people/users/settings/notifications/models pages, first-run wizard, one-click **Open Web UI** launch, neutral graphite theme, off-white primary actions, high-contrast grid hairlines and the Vigil eagle emblem/wordmark.
- Independent per-camera recording workers (system FFmpeg stream copy, optional PyAV, honest OpenCV re-encode fallback), 10 s segments, continuous/motion/event retention days, disk quotas/free-space emergency deletion, clip export and face-blur redaction.
- Motion-gated face detection with dlib CNN/HOG or optional InsightFace SCRFD, dlib ResNet or InsightFace ArcFace embeddings, tracklet voting, batch embedding, and unknown visitor grouping/review.
- Optional license-gated ONNX object detection with person-gated faces and zone/enter/leave/loiter/line/count rules.
- ONVIF WS-Discovery, Digest-authenticated profile selection/stream resolution and basic PTZ controls; RTSP/HTTP/file/webcam and `{stream}`/main/sub/third stream selection.
- Notification channels: SMTP, webhook with HMAC, MQTT (optional paho/HA discovery), ntfy, Telegram; retries, cooldown, quiet hours, routing filters/rules and delivery log.
- Local auth/RBAC: first-run admin setup, scrypt password hashes, HttpOnly SameSite sessions, CSRF, login lockout, API keys/scopes, admin/operator/viewer permissions, per-user TOTP/2FA with single-use recovery codes, Host-header hardening, audit log; face recognition off by default for new installs via `vigil setup`.
- People gallery with square face avatars, photo import, per-person thresholds, notification and watchlist flags, custom roles, DSR export/delete and unknown cluster management.
- Events log with camera, type, person, zone, score, snapshot preview, alerts-only filter, CSV export and filtered deletion.
- Headless Linux server mode with systemd install, Docker/compose, macOS experimental script, CLI management, and no Qt requirement.
- Local storage and private secrets: SQLite in WAL mode, DPAPI on Windows, Fernet on POSIX, optional embedding encryption at rest.
- Diagnostics page and `vigil doctor --json` for backend/providers, models/licenses, recording/storage/disk, ports, config warnings, queues, threads and database counts.
- Python 3.12-3.14 supported; dlib prefers the CC0 5-point landmark model with legacy 68-point fallback; no model weights or NVIDIA runtime DLLs are bundled by default.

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

- [Real-world usage](docs/real-world-usage.md): setup-to-exploitation playbooks, configuration/ops checklist, honest market-segment fit and pre-pilot acceptance.
- [Release 3.3.2](docs/releases/3.3.2.md): neutral graphite UI and emblem/wordmark refresh, border/spacing fixes, README screenshot refresh and verification evidence.
- [Release 3.3.1](docs/releases/3.3.1.md): desktop first-run/UI polish, WebSocket restream tunnel, Pillow removal, dlib/CI fixes and verification evidence.
- [Release 3.3.0](docs/releases/3.3.0.md): historical batteries-included release notes and verification evidence.
- [Capability matrix](docs/capability-matrix.md): what each install path ships and which external gates remain unverified.
- [Release 3.2.0](docs/releases/3.2.0.md): historical release highlights and verification evidence.
- [Architecture](docs/architecture.md): thread model, queues, database, and failure behavior.
- [Notifications](docs/notifications.md): channels, routing, quiet hours, Home Assistant examples and URL safety.
- [Security review](docs/security-review.md): 25 December 2026 review, fixes and residual notes.
- [Calibration](docs/calibration.md): how to measure and choose recognition thresholds.
- [Models](docs/models.md): dlib model files (5-point preferred), optional InsightFace packs, and fallback behavior.
- [InsightFace](docs/insightface.md): second recognition backend, model choice, calibration, and benchmarks.
- [Latency](docs/latency.md): the display path budget and how it is tested.
- [Performance review](docs/performance-review.md): hot-path measurements, settings audit, and limits.
- [Benchmarks](docs/benchmarks.md): reproducible harness commands and honest scale status.
- [Hardware sizing](docs/hardware-sizing.md): storage calculator formula and starting points.
- [Dependencies](docs/dependencies.md) and [Platforms](docs/platforms.md): Python 3.12-3.14, extras, providers, OS matrix.
- [Compliance starter pack](docs/compliance/README.md): notices, DPIA/RoPA, retention, DSR, incident response (**not legal advice**).
- [Comparisons](docs/comparisons/README.md): working feature comparison table.
- [Linux server](docs/linux-server.md): Ubuntu/Debian install, systemd, and CLI.
- [Packaging](docs/packaging.md): PyInstaller bundle, portable zip, installer, Docker and release checks.
- [Developer guide](docs/development.md): environment setup, invariants, verification matrix, Docker/CI/release workflow, and the remaining T1-T4/hardware backlog.
- [Design](docs/DESIGN.md): interface rules for the desktop console.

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
