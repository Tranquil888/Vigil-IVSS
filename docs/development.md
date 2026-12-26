# Developer guide and continuation runbook

This is the working guide for developers continuing Vigil after v3.3.2. It
records how the code is laid out, which invariants must not regress, how to
reproduce the verification matrix, how to run the remaining T1-T4 / physical
hardware gates, and what is still open. User-facing install instructions remain
in [README](../README.MD), [linux-server.md](linux-server.md), and
[platforms.md](platforms.md). The v3.3-v3.6 competitive backlog was consolidated
into the 3.3 line; external evidence gates remain in section 8.

## 1. Supported development environments

- **Production/test target:** Python **3.12, 3.13, 3.14** on Windows 10/11 x64
  and Linux x86_64/arm64. Base install is headless; Qt is the optional `gui`
  extra. macOS is experimental/community.
- **Tested baseline:** `constraints/recommended.txt`.
- **Do not** treat the historical Python 3.9 `dlib-env` checkout environment as
  a supported runtime; it exists for local GPU/dlib tests and is source
  compatible enough to run the suite. Clean Python 3.12/3.14 runs are the
  supported check.
- Current local baseline evidence (26 Dec 2026, v3.3.2): full Windows Python
  3.12.10 env with
  `.[dev,record,onnx,mqtt,gui,insightface,browsertest,winservice]` plus locally
  built CPU dlib 20.0.1 -> **789 passed, 4 skipped** (PySide6 6.12.1, PyAV
  19.1.0, onnxruntime 1.32.0, InsightFace 2.2, OpenCV 5.1.0.95, cryptography
  51.0.1, pywin32 312, Playwright 1.66.1); skips are 1 no-CUDA HOG probe + 3
  POSIX file-mode checks. Includes Playwright browser E2E/visual review,
  desktop first-run dialog/shell/gallery tests, branding/asset checks and
  real-go2rtc WebSocket proxy verification. The 3.3.2 release additionally
  verified the refreshed graphite UI, emblem/wordmark assets and demo
  `data/live-videos/` screenshots. The full developer environment's
  `pip-audit` reports Pillow 13.0.0 `CVE-2026-137940` (no fixed release;
  optional InsightFace/scikit-image chain); the shipped bundle excludes `PIL`
  and `release_check.ps1` enforces it.
- Prior v3.2.0 baseline evidence (25 Dec 2026): legacy Python 3.9.23 env
  **705 passed, 3 skipped** (POSIX-only permission tests); clean Python
  3.12.10 and 3.14.0 venvs **693 passed, 15 skipped** each (optional
  dlib/InsightFace model tests skipped when absent; paho-mqtt installed for the
  real localhost MQTT socket test). The Python 3.9/3.14 matrix was not re-run
  for v3.3.x locally; CI covers 3.12-3.14.

### Clean venv setup

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -e ".[gui,dev]" -c constraints\recommended.txt
$env:QT_QPA_PLATFORM = "offscreen"
.\.venv\Scripts\python.exe -m pytest -q
```

Optional extras are separate because they carry models, large wheels, or
non-commercial/native runtimes:

- `.[dlib]` — dlib (no Python 3.12+ binary wheel existed here; build/install
  separately if needed).
- `.[insightface]` — InsightFace package + ONNX Runtime; fetch a pack only
  after accepting its license:
  `scripts/fetch_insightface.py --dest <dir> --pack buffalo_sc --accept-license`.
- `.[onnx]` — ONNX Runtime for object/liveness models. Provider-specific wheel
  options:
  - `onnxruntime-gpu` (CUDA; match CUDA/cuDNN DLLs on `PATH`);
  - `onnxruntime-openvino` + `openvino` (verified with openvino 2025.4.1 for
    onnxruntime-openvino 1.24.1; `analysis/ort_runtime.py` discovers
    `openvino/libs` on Windows automatically);
  - `onnxruntime-directml` (Windows DirectML).
- `.[mqtt]` — `paho-mqtt>=2.0` for the MQTT/Home Assistant channel.
- `.[record]` - PyAV stream-copy path (audit wheel FFmpeg flags before
  redistribution; system FFmpeg is preferred). The default release/dev setup
  installs `.[gui,dev,record,onnx,mqtt]` plus `browsertest` for browser E2E,
  `winservice` on Windows, and `insightface` for the face-capable bundle.

Model/weight files are **never committed**. Point `face.models_dir` /
`detection.model_path` at a user-fetched directory or temporary folder. Local
`models/` and `test-dataset/` folders in a developer checkout may contain real
downloaded weights/datasets and are ignored by Git; leave them untracked.

### Why these pins matter

- `cryptography>=50,<52`: older releases had PYSEC-2026-3552/3553/3554 and
  GHSA-537c-gmf6-5ccf. Do not downgrade constraints.
- `pip-audit --strict` fails on the editable `vigil` distribution because it is
  not on PyPI; CI audits a `pip freeze` list excluding the local editable
  package (`-e`, `vigil==`, `vigil @`). Reproduce locally the same way.
- Python 3.13+ `threading.Thread` has an internal `_handle` attribute. Never
  name a `Thread` subclass method or attribute `_handle`; test socket helpers
  use `_serve_client`.

## 2. Repository map

| Area | Files | Notes |
|---|---|---|
| App composition | `src/vigil/core/app_context.py`, `app.py`, `server.py` | `AppContext` owns threads; GUI and headless are two hosts. Pending backup restore is applied explicitly in `app.py`/`server.py` before any DB connection opens, never by the generic `Database` constructor. |
| Configuration | `src/vigil/config/models.py`, `loader.py`, `config.example.toml` | Pydantic schema v2, profiles/schedules, per-camera overrides, vault-aware save, includes/env overrides. |
| Video/capture | `video/source.py`, `capture.py`, `decode.py`, `manager.py` | Capture publishes to one-slot `LatestFrame`; hardware decode is an OpenCV open parameter with honest status; local-file recording is paced with FFmpeg `-re`. |
| Recording/clips | `video/recording.py`, `video/clips.py`, `storage/recordings.py`, `storage/schema.py` | FFmpeg stream-copy first, PyAV next, OpenCV re-encode fallback; segment end uses mtime; force-finalize waits for killed FFmpeg. |
| Restream | `video/restream.py`, `web/restream_proxy.py` | Optional go2rtc sidecar; API/RTSP loopback-only; HTTP + WebSocket signaling relayed by authenticated same-origin proxy; MJPEG fallback; WebRTC media listener/candidate only external when `public_host` set; private config cleanup/process reaping. |
| Analysis | `analysis/pipeline.py`, `backend.py`, `insightface_backend.py`, `objects.py`, `liveness.py`, `motion.py`, `ort_runtime.py` | Model calls stay in inference workers; provider selection reports actual fallback; NanoDet handles ONNX Runtime 6-output order and strides 8/16/32/64. |
| Storage | `storage/db.py`, `schema.py` (schema v7 with TOTP columns/recovery codes), `writer.py`, `reader.py`, `auth.py`, `audit.py`, `roles.py`, `clusters.py`, `snapshots.py` | Single DB writer for events/notifications; readers are read-only; DB writer batches/dedupes; private pre-migration backups. |
| Web/API | `web/server.py`, `web/ui.py`, `web/static/*` | Stdlib threaded server, auth/CSRF/RBAC/audit, PWA, live MJPEG, timeline/scrub, events/people/cameras/settings/backups/diagnostics. |
| Backups | `backup.py`, `cli/backup.py` | Create/list/verify/stage restore, SQLite backup API pre-restore safety copy (captures WAL), explicit next-start restore, periodic `BackupScheduler` with pruning. |
| Notifications | `notify/channels.py`, `notify/routing.py`, `notify/notifier.py`, tests under `tests/notify/` | SMTP/webhook/ntfy/Telegram/MQTT/HA discovery, rules/quiet hours/retries; localhost real-socket integration tests for SMTP and MQTT. |
| ONVIF | `onvif/client.py`, `discovery.py`, `soap.py` | Digest SOAP, profiles/stream URI/PTZ, origin/redirect guards; virtual HTTP device test plus UI discovery/profile/PTZ controls. |
| Diagnostics/models/licenses | `diagnostics.py`, `model_manager.py`, `licenses.py`, `calibration_report.py` | Provider/status reporting, hash-pinned model registry, SBOM/license bundle, calibration report. |
| UI | `gui/`, `web/static/` | Qt Settings page notes schema-v2 edits go to web/TOML; web UI has no Node build step. |
| Packaging/release | `packaging/`, `scripts/build_*.ps1`, `scripts/release_check.ps1`, `Dockerfile`, `docker-compose.yml` | PyInstaller onedir, portable zip, Inno Setup installer, Docker/CI, license/SBOM checks. |
| Tools | `tools/core_benchmark.py`, `scale_benchmark.py`, `soak_test.py`, `provider_smoke.py`, `disk_calculator.py`, `latency_harness.py` | Reproducible evidence generators; see docs/benchmarks.md. |

## 3. Non-negotiable architecture invariants

Preserve these in every change; tests guard most of them:

1. **Display reads only `LatestFrame`** (capacity 1). `put`/`latest` never block.
   No queues, model calls, storage, or network work on the display path.
2. **Inference uses a bounded drop-oldest queue**. A slow consumer increases
   the drop counter, never display latency.
3. **Recording/storage/web never block capture/display**. Disk errors degrade
   visibly; retention/emergency deletion runs on its own thread.
4. **Only the DB writer thread writes events/notifications**; user-initiated
   people/role edits are short transactions through their stores.
5. **Live model calls stay in inference workers**; web/API threads only read
   snapshots, DB, recording files, and exported clips. Clip redaction uses a
   separate lazy offline backend with a mosaic fallback; it never shares the
   live inference lock.
6. **Model/package/provider failures degrade visibly**: report actual provider,
   fallback reason, or unavailable state; never silently claim GPU/model use.
7. **Secrets, passwords, tokens, embeddings, and biometric vectors never leak**
   to logs, API responses, diagnostics, or test artifacts. Redaction and
   embedding encryption stay enabled; vaults use DPAPI (Windows) / Fernet
   (POSIX).
8. **Local-first constraints**: no cloud service, cloud account, telemetry,
   paid tiers, bundled model weights, or bundled NVIDIA CUDA DLLs by default.
   Local web/API auth uses local accounts; outbound network only for configured
   cameras/ONVIF devices, notification channels, web clients, optional go2rtc
   loopback sidecar and explicit model fetches. Stream-copy recording avoids
   re-encoding; no GPL FFmpeg/libx264 packaging.
9. **Schema changes** must upgrade in place with a private pre-migration backup;
   staged backup restores apply on next startup before any DB connection.
10. **Loopback-only sidecars**: go2rtc API/RTSP bind loopback only and its
    HTTP/WebSocket signaling is relayed by Vigil's authenticated proxy; only
    the WebRTC media listener becomes external when `restream.public_host` is
    explicitly configured. It is never a dependency for MJPEG live view.

Key enforcement tests: `tests/test_latency_invariant.py`,
`tests/e2e/test_latency.py`, `tests/e2e/test_display.py`,
`tests/test_competitive_completion.py`, `tests/storage/`,
`tests/web/`, `tests/test_permissions.py`, `tests/test_secrets.py`.

## 4. Everyday verification commands

Run from the repository root with the chosen Python interpreter:

```powershell
$env:QT_QPA_PLATFORM = "offscreen"
.\.venv\Scripts\python.exe -m pytest -q --ignore=tests/browser
# Browser E2E + visual feedback screenshots (Playwright, dev/test only)
.\.venv\Scripts\python.exe -m pip install -e ".[browsertest]"
.\.venv\Scripts\python.exe -m pytest -m browser -q
.\.venv\Scripts\python.exe tools\core_benchmark.py
.\.venv\Scripts\python.exe tools\scale_benchmark.py --cameras 2 --seconds 5 --json
.\.venv\Scripts\python.exe tools\soak_test.py --cameras 8 --seconds 60 --fps 5 --width 640 --height 360 --output soak.json
.\.venv\Scripts\python.exe tools\soak_test.py --tier T1 --cameras 8 --seconds 3600 --output t1.json
.\.venv\Scripts\python.exe tools\provider_smoke.py --synthetic --json
.\.venv\Scripts\python.exe tools\decode_probe.py --source <url> --mode auto --json
.\.venv\Scripts\python.exe tools\rtsp_farm.py --mediamtx <path> --cameras 8 --seconds 30 --json
.\.venv\Scripts\python.exe scripts\license_check.py
.\.venv\Scripts\python.exe scripts\generate_sbom.py --output dist\vigil.sbom.cdx.json
node --check src\vigil\web\static\app.js
node --check src\vigil\web\static\sw.js
```

Focused checks used during v3.1/v3.2 work:

```powershell
.\.venv\Scripts\python.exe -m pytest -q tests/test_competitive_completion.py `
  tests/analysis/test_insightface_backend.py tests/analysis/test_objects_rules_competitive.py `
  tests/notify/test_mqtt_integration.py tests/notify/test_smtp_integration.py `
  tests/video tests/test_competitive_tools.py
```

- GUI tests need `QT_QPA_PLATFORM=offscreen` when no display is attached.
- `tests/analysis/test_models.py` skips when `dlib` is not installed; if dlib IS
  installed but model files are missing it skips only via `HAS_MODELS`.
- Optional InsightFace model tests skip without the package/pack. Fetch packs
  into a temp directory only; never commit them.
- `tools/core_benchmark.py` gives fast hot-path feedback; `scale_benchmark.py`
  uses synthetic local files and does not prove RTSP/4MP/T1-T4 scale.

## 4.1 Common extension checklists

- **Add/modify a config field:** add to the relevant `Section` model in
  `config/models.py` (and `ProfileConfig`/`_PROFILE_SECTION_MODELS` if it can
  be profile-scoped), update `config.example.toml`, wire it in
  `AppContext.apply_config()`/`reconfigure` with a signature check if live
  apply matters, mask/vault secrets in `secrets.py` and `web/server.py`, add
  config tests, and update docs. `VigilConfig` is strict (`extra="forbid"`).
- **Add a web page/API route:** register method, anchored regex, permission
  name and handler in `WebApp._routes`; mutations automatically require CSRF
  for session auth and should call `self._audit(...)`. Escape HTML via
  `escape`, add new static names to `_STATIC_FILES` and adjust CSP only when
  necessary, keep heavy work off the server thread, and test permission
  denial/CSRF/404 paths.
- **Add an object/face model:** register name, kind, filename, HTTPS URL,
  pinned SHA256/size, license and notice in `model_manager.py`; add/update the
  fetch script and license inventory in `licenses.py`/`THIRD_PARTY_LICENSES.md`;
  test decoder shape/order and missing-model degradation. Never commit
  weights; models are user-fetched with explicit `--accept-license`.
- **Add a notification channel:** extend `ChannelConfig.type`, implement an
  adapter in `notify/channels.py`, add secrets to `_config_secrets` and vault
  masking, retries/cooldown/routing tests, localhost socket integration where
  possible, and docs. Missing optional packages must return an explicit
  unavailable reason.
- **Add a provider:** update `analysis/ort_runtime.py` path discovery,
  `analysis/objects.py` and `analysis/insightface_backend.py` selection/fallback
  status, `tools/provider_smoke.py`, config `device`/provider validation,
  `docs/platforms.md`, and tests. Always report the provider actually used.
- **Add a table/column:** update `storage/schema.py` (table/column,
  `EXPECTED_TABLES`, migration helpers, `SCHEMA_VERSION`), keep pre-migration
  backup behavior, add Reader/store methods, and test upgrade from the prior
  schema. Event-stream writes still belong in `DBWriterThread`; short user
  edits can use their stores.
- **Add a recording/streaming feature:** preserve the display/inference queue
  invariants, make failures visible in `status()/stats()/diagnostics`, add
  cleanup/reaping, and verify shutdown at 1/8/64+ synthetic cameras.
- **Update user behavior:** update README/docs/CHANGELOG, bump version files
  only for a release, and keep remaining non-claims honest.

## 5. Provider matrix verification

Run `tools/provider_smoke.py --onnx-model <nanodet.onnx> --json` in each
isolated environment because provider wheels share the `onnxruntime` package
name and conflict if installed into one environment:

- base: CPU; `onnxruntime-gpu` (CUDA/TensorRT listing) for CUDA;
- `onnxruntime-directml` for Windows DirectML;
- `onnxruntime-openvino` + `openvino` for OpenVINO (verified 1.24.1 +
  2025.4.1; newer OpenVINO may mismatch the provider DLL — use the matching
  pair and let `analysis/ort_runtime.py` add the `openvino/libs` path on
  Windows);
- macOS/CoreML and Linux/AMD ROCm require their platform hardware; XNNPACK was
  not available in these wheels; TensorRT needs the TensorRT runtime.

Provider evidence is recorded in [benchmarks.md](benchmarks.md). If you add a
provider, update `analysis/ort_runtime.py`, `analysis/objects.py`,
`analysis/insightface_backend.py`, `tools/provider_smoke.py`, docs, and tests.

## 6. Docker (local and CI)

Local Docker Desktop was verified on the current host during 3.1.0 (25 Dec
2026: Docker 26.0.0, containerized Linux engine). During the final 3.2.0
release pass the daemon was unreachable (`Internal Server Error` on the named
pipe / backend `no connected NIC`), so treat local Docker as unverified until
`docker info` works again; the GitHub Actions buildx job remains the CI
verification path. **Do not restart/kill Docker Desktop or WSL to "fix" a
transient issue unless you have checked it is safe; that can wedge the WSL
backend.** Use the existing daemon read-only/container commands only:

```powershell
docker info --format '{{.ServerVersion}} {{.OperatingSystem}} {{.OSType}}'
docker compose config
docker build -t vigil:local-verify .
docker run -d --name vigil-local-smoke -p 127.0.0.1:18080:8080 `
  -e VIGIL_CONFIG=/config/config.toml -e VIGIL_DATA_DIR=/data vigil:local-verify
Invoke-RestMethod http://127.0.0.1:18080/api/health
docker inspect --format 'user={{.Config.User}} health={{.State.Health.Status}}' vigil-local-smoke
docker rm -f vigil-local-smoke
```

Instance Health: `{"ok":true,"version":"3.3.2"}` (or the installed version);
container user is `vigil` (`uid=10001`). Do not leave smoke containers running.

If Docker Desktop's WSL backend is unhealthy, capture the exact error before
touching anything; do not run `wsl --shutdown` blindly. The same Dockerfile and
health check run in the `docker-build` GitHub Actions job on
`ubuntu-latest` with buildx/QEMU, building both `linux/amd64` and
`linux/arm64` images (the health smoke runs on amd64). Local verification above
is amd64 unless an arm64 runner was used.

## 7. CI, release and packaging

- Workflows:
  - `.github/workflows/quick-check.yml`: single Python 3.12 headless job on
    pushes to `master` (docs/markdown-only pushes ignored) running the license
    check plus fast non-GUI tests.
  - `.github/workflows/ci.yml`: full matrix on `pull_request` and
    `workflow_dispatch` with superseded-run cancellation (security-licenses,
    docker-build amd64+arm64 via buildx/QEMU, cpu-tests Windows 3.12/3.13/3.14,
    minimum-deps, insightface-cpu Windows/Linux 3.12-3.14, linux-headless
    Debian 13/Ubuntu 24.04/26.04 x64/arm64, linux-gui, linux-dlib,
    provider-smoke).
  - `.github/workflows/browser-e2e.yml`: Playwright browser E2E/visual review
    on `pull_request` and `workflow_dispatch` with superseded-run cancellation.
  - `.github/workflows/soak.yml`: manual `workflow_dispatch` only; use a
    self-hosted runner for a full 24 h run (timeout 1500 min, growth gate 5%).
- Security job: license bundle check, SBOM generation, and
  `pip-audit --strict -r requirements-audit.txt` where editable/local `vigil`
  is excluded. `minimum-deps` installs `constraints/min.txt`.
- Version bump: `pyproject.toml`, `src/vigil/__init__.py`, README badge/text,
  `CHANGELOG.md`, `packaging/vigil.iss`, `scripts/build_portable.ps1`,
  `scripts/build_installer.ps1`, `docs/packaging.md` defaults, `docs/`.
  Current version floor is Python 3.12+.
- Windows artifacts (verified v3.3.2):
  - clean Python 3.12 venv
    `pip install -e ".[dev,record,onnx,mqtt,gui,insightface,browsertest,winservice]"`
    plus locally built CPU `dlib==20.0.1`; `scripts/build_cpu.ps1 -Clean -Python <venv python>`;
  - `scripts/build_portable.ps1 -Version 3.3.2 -Force` ->
    `dist\Vigil-portable-3.3.2.zip` (250.1 MB, SHA256
    `E7B086A3834C381F49EFF3F014D0791C2BC68C00052766FD1E97C161709E6044`) + `.sha256`;
  - Inno Setup 6 (`C:\Users\<user>\AppData\Local\Programs\Inno Setup 6\ISCC.exe`):
    `scripts/build_installer.ps1 -Version 3.3.2` ->
    `dist\installer\Vigil-3.3.2-setup.exe` (177.2 MB, SHA256
    `44D1F94EAD66A199F881CFC3B4D583C71B47F1CA5224BC67389A358CA25AA09E`) + `.sha256`;
  - `scripts/release_check.ps1 -BundlePath dist\Vigil -Seconds 8` must pass
    executable/CLI/PyAV/ONNX/no-weights/no-Pillow/size/zip/installer/start/
    stderr/log checks (the ONNX check searches recursively under `_internal`).
  - Bundle `dist\Vigil` was 580.3 MB with `Vigil.exe`/`vigil-cli.exe` (27.5 MB
    each), PyAV, ONNX Runtime, InsightFace, CPU dlib 20.0.1 and pywin32
    packages, the new `vigil.ico`/emblem/wordmark assets, and 0 `.onnx`/`.dat`;
    `PIL` is explicitly excluded (no Pillow in the artifact). The full
    developer environment's `pip-audit` still reports Pillow 13.0.0
    `CVE-2026-137940` (optional InsightFace/scikit-image chain, no fixed release).
  - Bundles built without CUDA DLLs are CPU/motion/ONNX; never add model
    weights or NVIDIA DLLs automatically. `VIGIL_BUNDLE_CUDA=1` requires
    NVIDIA-signed DLLs and legal redistribution clearance.
  - Historical v3.3.1/v3.3.0/v3.2.0 artifact hashes are kept in `docs/packaging.md`.
- Release flow: commit -> push branch/master -> wait for all CI jobs green ->
  annotated tag (`v3.3.2` points at the release commit; verify with
  `git rev-parse v3.3.2`) -> force/push only when updating a release
  intentionally -> GitHub release with source zip/portable/installer/`.sha256`/
  SBOM assets. The release notes must keep the non-claims list below. The
  v3.4-v3.6 roadmap slices are documented as delivered in the 3.3 line, not
  separate releases.

### Browser E2E and visual feedback

`tests/browser/` holds the Playwright Chromium flow: login → add a local
H.264 file camera (generated by `scripts/make_h264_fixture.py` with PyAV or
system FFmpeg) → wait for an indexed recording → play in `<video>` → export a
clip and verify MP4/`h264` when `ffprobe` is present. It also captures
screenshots of Live, Events, Playback, Cameras, People, Settings,
Notifications, Models and Users for visual review. Set
`VIGIL_SCREENSHOT_DIR` to keep them; set `VIGIL_CHROME` to force a specific
Chrome/Chromium executable, otherwise Playwright's bundled Chromium or a
system browser is used. `.github/workflows/browser-e2e.yml` installs FFmpeg
and runs `pytest -m browser -q`.

## 8. Remaining gaps and exact next actions

> The actionable, sequenced backlog for the work below is in
> [competitive-plan-remaining.md](competitive-plan-remaining.md) (v3.3–v3.6 tasks,
> test gates and evidence requirements). This section remains the quick list of
> external gates.

These are **verification/external gates**, not hidden P0 software paths. Record
new evidence in [benchmarks.md](benchmarks.md) and update
[competitive-plan.md](competitive-plan.md) 13.5-13.7; do not claim a gate passed
until the raw report/artifact exists.

1. **T1 1-hour run (8 cameras, 4MP H.264 15 FPS + 5 FPS face analysis)**
   - Need 8 realistic RTSP streams (MediaMTX/FFmpeg; H.264, 2688x1520, 15 FPS,
     burned clocks), 1 hour wall-clock, RTX 3050-class host.
   - Acceptance: 0 dropped analysis frames over 1 h; display p95 < 50 ms; RAM
     < 3 GB; no write errors/segment gaps; publish raw JSON/logs.
   - Current evidence: 120 s synthetic 8-camera 640x360 run only.
2. **T2 1-hour run (32 cameras, 8-16 analyzed, 5 FPS, GPU/accelerated decode)**
   - Acceptance: 0 write errors, recording continuity >= 99.9%, CPU < 40% with
     hwdecode, RAM < 5 GB.
   - Current evidence: short 32-camera record-only synthetic smoke.
3. **T3/T4 24-hour soaks (64 / 128 cameras)**
   - Record all stream-copy; analyze 16-24; face on 8-12 / 8. Acceptance: no
     segment gaps > 1 s except outages; bounded DB growth; memory growth < 5%
     over 24 h; 16 live tiles responsive. Use `tools/soak_test.py` and
     `.github/workflows/soak.yml` on self-hosted/reference hardware; publish
     raw report.
4. **Physical ONVIF / RTSP hardware interop**
   - Test 2+ real camera vendors: discovery, Digest auth, main/sub profile
     resolution, PTZ, reconnect/process-kill recovery. Add vendor notes under
     `docs/`.
5. **Real provider/hardware matrix**
   - OpenVINO GPU/NPU on Intel iGPU/NPU; CoreML on Apple Silicon macOS;
     VideoToolbox decode on macOS; ROCm on Linux/AMD. CPU/CUDA/DirectML/
     OpenVINO-CPU already pass; CoreML/ROCm are untested on this host.
6. **Windows clean-VM installer and signing**
   - Install `Vigil-3.3.2-setup.exe` in a clean VM, verify startup/health/
     uninstall plus optional service boot (`winservice` extra),
     then pursue code signing/SignPath. Current installer is unsigned;
     `release_check.ps1` passed locally.
7. **Optional P1 liveness model**
   - Audit a permissive/commercially compatible liveness ONNX model, add a
     hash-pinned registry/license notice if appropriate, validate spoof
     rejection on a held-out set, and document limits. No weights are bundled;
     the hook already degrades visibly.
8. **Legal/counsel review**
   - Review privacy notices/DPIA/RoPA templates, InsightFace non-commercial
     model terms, COCO dataset terms for NanoDet, FFmpeg/OpenCV LGPL notices,
     and CUDA/NVIDIA redistribution policy. This project is not legal advice.
9. **P1/P2 backlog (after P0 evidence)**
   - ONVIF PullPoint events/autotracking, multi-camera synchronized playback
     scrub, real SMTP TLS/HA deployment, optional semantic search/LPR/audio
     (CI now builds arm64 Docker; local arm64 hardware verification remains
     external). Per-user TOTP/2FA is now implemented and tested; zones/rules
     have a canvas editor; enterprise SSO remains out of scope.
10. **Local artifact housekeeping**
    - `dist/` and `build/` are ignored build outputs; release assets live on
      GitHub. `docs/market-analysis-and-roadmap.md` is now labeled as the
      historical 2.3.0 baseline; keep provenance but do not use it as current
      product status. The current plan is `docs/competitive-plan.md`; reviews
      are `docs/security-review.md` and `docs/performance-review.md`.

## 9. Useful references

- [Architecture](architecture.md) — thread model, data flow, clocks, schema,
  failure behavior, invariant locations.
- [Competitive plan](competitive-plan.md) — exit criteria, T1-T4 definitions,
  workstreams, §13.5 status and gaps.
- [Benchmarks](benchmarks.md) — exact commands and honest measurements.
- [Packaging](packaging.md) — PyInstaller/spec/installer/release check.
- [Dependencies](dependencies.md) — extras, pins, provider policy.
- [Platforms](platforms.md) — OS/hardware/provider support policy.
- [Models](models.md) / [InsightFace](insightface.md) — model licenses,
  fetch flows, calibration, provider behavior.
- [Linux server](linux-server.md) — systemd installer, Docker, CLI.
- [Compliance](compliance/README.md) — templates (not legal advice).
- [Latency](latency.md) / [Performance review](performance-review.md) — hot-path
  budgets and measurements.
