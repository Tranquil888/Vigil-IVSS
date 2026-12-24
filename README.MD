<div align="center">

<h1>Vigil</h1>

<p><strong>Local camera surveillance with face recognition that keeps the live view responsive.</strong></p>

<p>
  <img alt="Version 2.3.0" src="https://img.shields.io/badge/version-2.3.0-34D058?style=flat-square&labelColor=15181B">
  <img alt="Python 3.9 and 3.12" src="https://img.shields.io/badge/python-3.9%20%7C%203.12-2E3337?style=flat-square&labelColor=15181B">
  <img alt="Windows and Linux" src="https://img.shields.io/badge/platform-Windows%20%7C%20Linux-2E3337?style=flat-square&labelColor=15181B">
  <a href="LICENSE"><img alt="MIT License" src="https://img.shields.io/badge/license-MIT-34D058?style=flat-square&labelColor=15181B"></a>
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

Vigil watches a few cameras on one machine, recognizes people you have enrolled, logs what happened, and keeps the live grid responsive while it runs. Everything runs locally. There is no account, no cloud service, and no network call after the model files are downloaded.

Version 2.3.0 adds the optional InsightFace second recognition backend (SCRFD + ArcFace `buffalo_s`, 512-d), model-aware thresholds and storage, verified model pack fetching with license notices, live backend switching, multi-stream capacity tooling, and held-out false-positive/known-unknown validation. See [CHANGELOG.md](CHANGELOG.md) for the full list.

## Highlights

- Live grid and single-camera views with draggable dividers, a Columns selector, and a visible placeholder grid when no camera is enabled.
- Motion-gated face detection with dlib CNN/HOG or optional InsightFace SCRFD, dlib ResNet or InsightFace ArcFace embeddings, tracklet voting, and unknown visitor grouping.
- People gallery with square face avatars, photo import, per-person thresholds, notification and watchlist flags, and custom roles managed from the UI or CLI.
- Events log with camera, type, person, zone, score, snapshot preview, alerts-only filter, and CSV export.
- Headless Linux server mode with systemd install, CLI management, and no Qt requirement.
- Local storage and private secrets: SQLite in WAL mode, DPAPI on Windows, Fernet on POSIX
- Optional InsightFace backend with lightweight SCRFD + ArcFace (`buffalo_s`, 512-d) alongside dlib, model-aware thresholds, and measured multi-stream performance on mid-range GPUs.
- Diagnostics page and `vigil doctor` report for backend, models, queues, threads, and database counts.

## Screenshots

The feeds are sample clips played from disk. The person names shown are demo labels, not real identities.

![Live page with four cameras and recognition overlays](docs/images/live-grid.jpg)

Four cameras on the Live page. Each tile paints from its own last-frame slot while the inference worker names people in view.

![Events page](docs/images/events.png)

Events keeps one row per visit with camera, type, person, and score.

![Settings page](docs/images/settings.png)

Settings edits the TOML configuration in place. Most changes apply without a restart; `start_minimized` and `storage.data_dir` apply on the next launch.

## Quick start

Requirements: Windows 11 desktop, or a headless Ubuntu 22.04/24.04/26.04 or Debian 12/13 server. Python 3.9 or 3.12 on Windows. A webcam, RTSP stream, or video file. An NVIDIA GPU is optional.

On Windows:

```powershell
.\scripts\setup_env.ps1
.\.venv\Scripts\python.exe -m vigil.app
```

The setup script creates `.venv`, installs the project with `gui` and `dev`
extras, and downloads the three dlib model files. Pass `-SkipModels` if you
manage models yourself. To include the optional InsightFace backend and its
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
.\.venv\Scripts\python.exe -m pip install -e ".[gui,dev]"
.\.venv\Scripts\python.exe scripts\fetch_models.py --dest "$env:LOCALAPPDATA\Vigil\models"
.\.venv\Scripts\vigil-gui.exe
```

The headless server install, systemd unit, CLI commands, and Linux compatibility table are in [docs/linux-server.md](docs/linux-server.md). On a server, run `vigil serve`, `vigil doctor`, `vigil config validate`, and management commands such as `vigil roles ...`, `vigil people ...`, and `vigil events ...`.

Data and configuration live outside the repository:

| Path | Contents |
|---|---|
| `%APPDATA%\Vigil\config.toml` | Configuration written by Settings |
| `%LOCALAPPDATA%\Vigil\vigil.db` | SQLite events, people, embeddings, clusters |
| `%LOCALAPPDATA%\Vigil\models\` | dlib model files and optional `insightface\<pack>\` models |
| `%LOCALAPPDATA%\Vigil\snapshots\` | Event snapshots |

Set `VIGIL_CONFIG` to choose another config file and `VIGIL_DATA_DIR` to move the data directory. On Linux the defaults follow XDG paths. See [docs/linux-server.md](docs/linux-server.md) and [docs/architecture.md](docs/architecture.md).

## Documentation

- [Architecture](docs/architecture.md): thread model, queues, database, and failure behavior.
- [Calibration](docs/calibration.md): how to measure and choose recognition thresholds.
- [Models](docs/models.md): dlib model files, optional InsightFace packs, and fallback behavior.
- [InsightFace](docs/insightface.md): second recognition backend, model choice, calibration, and benchmarks.
- [Latency](docs/latency.md): the display path budget and how it is tested.
- [Performance review](docs/performance-review.md): hot-path measurements, settings audit, and limits.
- [Linux server](docs/linux-server.md): Ubuntu/Debian install, systemd, and CLI.
- [Packaging](docs/packaging.md): PyInstaller bundle, portable zip, installer, and release checks.
- [Design](docs/DESIGN.md): interface rules for the desktop console.

## Development

```powershell
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe tools\core_benchmark.py
```

The test suite covers configuration, queues, SQLite storage, capture backoff, motion zones, tracking, decisions, unknown grouping, the pipeline, notifier behavior, GUI pages, live config apply, and the display latency invariant. GUI tests use `QT_QPA_PLATFORM=offscreen` when no display is present. See [CONTRIBUTING.md](CONTRIBUTING.md) for setup, checks, and pull request guidelines.

Build a local bundle:

```powershell
.\scripts\build_cpu.ps1
.\scripts\build_portable.ps1 -Version 2.3
.\scripts\build_installer.ps1 -Version 2.3
```

The installer script requires Inno Setup 6. Release checks and packaging notes are in [docs/packaging.md](docs/packaging.md).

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
