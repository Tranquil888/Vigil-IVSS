# AGENTS.md — Contributing to Vigil-IVSS

Vigil is a local-first, single-machine NVR and face-recognition application with
a Qt desktop console and an embedded stdlib web/API server. This file is the
working contract for coding agents and contributors. Read it with
`docs/DESIGN.md`, `docs/architecture.md`, and `docs/development.md` before making
non-trivial changes.

## 1. Ground rules

- Inspect the relevant code and tests before editing. Prefer the smallest
  focused change over a rewrite.
- Preserve existing Frigate-style page structure, button placement, rail/top
  bar layout, and public behavior unless the task explicitly changes them.
- Never commit or print credentials, camera URLs with passwords, biometric
  photos/embeddings, API keys, real camera footage, downloaded model weights,
  databases, build output, or local environment files.
- Do not download model weights, bake model files into tests, or add runtime
  model downloads. Optional models are user-fetched with explicit license
  acceptance.
- Do not commit, push, tag, or publish a release unless the user explicitly
  asks for it.
- Use the project virtual environment (`.venv` on Windows/Linux). Avoid
  installing heavyweight optional packages unless the task requires them.
- Keep dependencies aligned with `pyproject.toml` and `constraints/`; do not
  loosen the `cryptography>=50,<52` pin or add an unbounded upper limit without
  a compatibility test.

## 2. Repository map

| Area | Where | Responsibility |
|---|---|---|
| Composition root | `src/vigil/core/app_context.py`, `app.py`, `server.py` | Owns long-lived workers; desktop and headless hosts share `AppContext`. |
| Configuration | `src/vigil/config/models.py`, `loader.py`, `config.example.toml` | Strict Pydantic schema v2, includes/profiles/schedules, secret-aware save. |
| Capture/video | `src/vigil/video/{source,capture,decode,manager,recording,clips,restream}.py` | Frame sources, supervisors, LatestFrame, recording, clips, go2rtc sidecar. |
| Analysis | `src/vigil/analysis/` | Face/object backends, motion, tracker, rules, unknown grouping, liveness hook, ORT runtime. |
| Storage | `src/vigil/storage/` | SQLite schema v7, single DB writer, readers, auth/RBAC, audit, people, embeddings, clusters, recordings. |
| Web/API | `src/vigil/web/server.py`, `ui.py`, `static/` | Stdlib threaded server, HTML shell, auth/CSRF/RBAC/audit, media, static PWA assets. |
| Desktop GUI | `src/vigil/gui/` | Qt shell/pages/widgets, theme/QSS, setup wizard, tray icon, resources. |
| Notifications | `src/vigil/notify/` | SMTP, webhook/HMAC, MQTT/HA, ntfy, Telegram, routing, quiet hours, retries. |
| ONVIF | `src/vigil/onvif/` | WS-Discovery, Digest/WSSE SOAP, profiles, PTZ, redirect/origin guards. |
| CLI | `src/vigil/cli/` | Headless management; never imports PySide6. |
| Diagnostics/models | `diagnostics.py`, `model_manager.py`, `licenses.py`, `calibration_report.py` | Honest backend/provider status, pinned model registry, license/SBOM, calibration. |
| Tests | `tests/` | Unit, integration, e2e, GUI, browser, visual, docs and packaging checks. |
| Packaging/release | `packaging/`, `scripts/`, `deploy/`, `Dockerfile`, `docker-compose.yml`, `.github/workflows/` | PyInstaller bundle, portable zip, Inno Setup installer, Docker/CI, release checks. |
| Tools | `tools/` | Benchmarks, soak/scale/latency/provider/decode/ONVIF probes. |
| Docs | `README.MD`, `docs/README.md`, `docs/` | User docs, release notes, design/architecture/operations/evidence. |

## 3. Setup and everyday commands

```powershell
# Windows source setup
.\scripts\setup_env.ps1

# Clean supported environment (example)
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[gui,dev]" -c constraints\recommended.txt
$env:QT_QPA_PLATFORM = "offscreen"
.\.venv\Scripts\python.exe -m pytest -q
```

Useful extra groups: `record` (PyAV), `onnx` (ONNX Runtime), `gui` (PySide6),
`dlib`, `insightface`, `mqtt`, `winservice`, `browsertest` (Playwright),
`dev` (pytest, PyInstaller, license/SBOM tools). Base and server installs must
remain headless and must not require Qt, dlib, PyAV, ONNX Runtime, or Pillow.

```powershell
# Core verification
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m pytest -m browser -q
.\.venv\Scripts\python.exe tools\core_benchmark.py
.\.venv\Scripts\python.exe scripts\license_check.py
.\.venv\Scripts\python.exe scripts\generate_sbom.py --output dist\vigil.sbom.cdx.json
node --check src\vigil\web\static\app.js
node --check src\vigil\web\static\models.js
node --check src\vigil\web\static\settings.js
node --check src\vigil\web\static\zones.js
```

Linux uses `.venv/bin/python`. Headless CI must not import Qt. `tests/gui`
uses `QT_QPA_PLATFORM=offscreen` and skips cleanly when PySide6 is unavailable.

## 4. Non-negotiable architecture invariants

1. **Display path never blocks.** `LatestFrame` has capacity 1; `put` replaces
   and returns immediately, `latest` never waits. `VideoTile` polls only
   `LatestFrame` and overlays; never add queues, model calls, DB writes,
   storage, or network waits to the display path.
2. **Inference uses bounded drop-oldest queues.** Slow consumers increase drop
   counters, not display latency. Capture supervisors never wait on inference.
3. **Recording, storage, web, restream, backup and notifier never block
   capture/display.** Disk or network failures degrade visibly via status,
   diagnostics, logs and counters.
4. **DB writer owns event/notification inserts.** `DBWriterThread` is the only
   writer for event/notification rows and batches/dedupes them. User-initiated
   people/role/auth/audit/recording metadata edits may use short transactions
   through their stores; never run long writes on capture/display paths.
5. **Live model calls stay in the inference worker.** Web threads only read
   display queues, DB snapshots, recording files and exported clips. Clip
   redaction uses a separate lazy offline backend with a mosaic fallback, never
   the live inference lock.
6. **Clocks stay separate.** `Frame.captured_at` is monotonic (age/timeouts/
   overlay expiry); `Frame.wall_time` and event timestamps are epoch time.
7. **Fail visibly.** Missing models/packages/providers/binaries must report an
   explicit `unavailable`, degraded state, or fallback reason. Never claim a
   provider, GPU, model, or notification was used when it was not.
8. **Local-first/no telemetry.** No cloud account/service, telemetry, paid
   tier, bundled model weights, or default NVIDIA CUDA DLLs. Outbound traffic
   is limited to configured cameras/ONVIF devices, notification channels,
   optional loopback go2rtc, and explicit model fetches.
9. **Thread shutdown is ordered.** Follow `AppContext.shutdown()` and worker
   stop events/join timeouts. Qt owns no worker/DB calls. Worker callbacks to
   Qt go through signals (`ToastBridge`) onto the GUI thread.
10. **No `_handle` attribute/method on `Thread` subclasses.** Python 3.13+
    reserves `threading.Thread._handle`; use names such as `_serve_client`.
11. **Pending backup restore runs before any DB connection opens.** Only
    `app.py`/`server.py` apply it explicitly; do not move that into `Database`.
12. **Loopback-only sidecars.** go2rtc API/RTSP bind loopback; Vigil's
    authenticated same-origin proxy relays HTTP and WebSocket signaling.
    `restream.public_host` may expose only the WebRTC media listener. MJPEG is
    always the fallback and must not depend on go2rtc.

Key guard tests: `tests/test_latency_invariant.py`, `tests/e2e/test_latency.py`,
`tests/e2e/test_display.py`, `tests/test_competitive_completion.py`,
`tests/storage/`, `tests/web/`, `tests/test_permissions.py`,
`tests/test_secrets.py`.

## 5. Configuration, secrets and data safety

- `config/models.py` is the only config schema (`VigilConfig` is strict:
  `extra="forbid"`). Add fields to the right section/profile model, then update
  `config.example.toml`, `AppContext.apply_config()`/`reconfigure()` signature
  checks, secret masking/vaulting, tests and docs.
- A setting must affect runtime behavior or say clearly that it applies next
  launch. Keep config saves preserving includes, profiles, schedules, comments
  where supported, and vault references.
- Secrets live in the platform vault (`DPAPI` on Windows, `Fernet` on POSIX),
  are masked in config GET/UI/logs, and are never echoed by API responses.
  Use `SecretStore`, `protected_config`, and channel-scoped vault keys; never
  accept arbitrary `vault:` references.
- Never log secrets, password/token values, embeddings, biometric vectors,
  full camera URLs with credentials, or raw config secrets. Use structured
  logging: `log.info("message", extra={"event": "component.action", ...})`.
  Apply `redact_text` to error/output surfaces.
- Keep config, DB, snapshots, recordings, backups, people photos and models
  under the data directory with private permissions. Resolve stored media
  paths with `resolve_under(root, stored)`; never trust a path from config,
  DB, or request data directly.
- Model registry entries require HTTPS URLs, explicit license acceptance,
  pinned SHA-256 and size limits, allowlisted extraction, and clear notices.
  Never add a model without updating `model_manager.py`, license inventory,
  fetch script/docs, and tests. The release bundle excludes `PIL`/Pillow.

## 6. SQLite and migrations

- SQLite uses WAL, `foreign_keys=ON`, `synchronous=NORMAL`; schema is version
  **7**. Schema changes must update `storage/schema.py` (`SCHEMA_VERSION`,
  tables/columns/migration helpers), preserve private pre-migration backup
  behavior, add store/reader methods, and test upgrade from the prior schema.
- Readers open their own read-only connection (`Reader`); web/API list endpoints
  stay bounded (limit/range pagination) and never write.
- Use SQLAlchemy Core bound parameters; never interpolate user input into SQL.
- Embeddings are little-endian float32 blobs keyed by model id
  (`dlib_resnet_v1`, `insightface_<pack>`). Keep embedding spaces separate,
  rebuild the gallery from enabled people only, and never expose vectors.
- Backups use the SQLite backup API, verify integrity/required tables, and stage
  restores for next startup with a pre-restore safety copy.

## 7. Web/API and frontend rules

- The server is a stdlib threaded HTTP server. Every route is registered in
  `WebApp._routes` with method, anchored regex, permission and handler.
  Mutations require CSRF for session auth and must call `self._audit(...)`.
  Enforce RBAC/scopes in the service layer, not only by hiding UI controls.
- Validate request size/depth/types; reject unsupported framing and bad
  JSON/TOML; never leak tracebacks/secrets. Restrict outbound URLs with the
  existing SSRF/redirect guards; keep Host-header allowed-host hardening.
- Escape all dynamic HTML with `ui.escape` (or build DOM nodes with
  `textContent`/`createElement`). Do not inject untrusted HTML.
- CSP is `style-src 'self'`: **no inline style attributes, inline scripts, or
  inline event handlers**. Add new static assets to `_STATIC_FILES` in
  `server.py` and to the shell cache in `static/sw.js` (bump cache version);
  update `manifest.webmanifest` when branding/PWA icons change.
- Vanilla JS only (no Node build step). Keep `app.js`, `models.js`,
  `settings.js`, `zones.js` syntax-checked; prefer existing `data-*` hooks.
- Media endpoints must use range handling/containment and stay off model locks.
  MJPEG/SSE/restream must not block the accept loop or capture threads.
- Auth: scrypt hashes, HttpOnly SameSite session cookies, CSRF per session,
  login lockout + per-IP budget, constant-time checks, TOTP replay prevention,
  hashed single-use recovery codes, last-enabled-admin guard inside the
  transaction, hashed/scoped API keys. Loopback-only setup must use the raw
  peer address and refuse proxy headers unless `setup_token` is configured.

## 8. UI/UX and branding

- Follow `docs/DESIGN.md`. The interface is flat, dense and Frigate-like:
  neutral graphite surfaces, off-white primary actions, muted green only for
  active/live/selection signals, red/amber for semantic alerts/danger.
- Preserve high-contrast grey/whitish structural borders around grids, panels,
  inputs and video tiles. Spacing follows a 4px grid; controls use 8px radii and
  cards/panels 12px (or documented tokens). No gradients, glows, colored
  shadows, blur or decorative blobs.
- Keep one icon language (Qt painted line icons or existing web marks), one
  size/stroke, icons inherit text color. No emoji as UI icons.
- Preserve existing page/button layouts unless explicitly asked. Fix padding,
  alignment, overflow, focus, pressed and checked states without redesigning
  the shell. Keep comments/help text short, plain, no hype, no exclamation
  marks or unverified claims.
- Desktop: use `gui/theme.py` tokens and `resource_path()`; do not hardcode
  colors in widgets. Keep light and dark palettes passing WCAG contrast and
  radius/no-gradient tests in `tests/gui/test_theme.py`. GUI updates from
  workers cross via signals onto the Qt thread.
- Web: use `web/static/app.css` tokens, 4px spacing, responsive breakpoints
  (1000/820/520px) and real empty/loading/error/status states. Keep focus
  visible for keyboard users and controls usable on mobile.
- Branding assets: the Vigil eagle emblem/wordmark/app icon live in
  `src/vigil/web/static/`, `src/vigil/gui/resources/` and `docs/images/`.
  Packaging must include `gui/resources/*.png`, `gui/resources/*.ico`,
  `web/static/*`; keep the executable/installer icon in sync.

## 9. Analysis, recording, notifications and ONVIF

- Face pipeline: motion-gated sampling -> optional object person gate ->
  tracker -> quality gate -> embedding/gallery -> tracklet voting -> events/
  overlays. Preserve thresholds/config overrides, unknown grouping, calibration
  report, and the `validated: false` liveness caveat.
- Add object/face model support with actual provider selection/fallback
  reporting in `analysis/ort_runtime.py`, `objects.py`,
  `insightface_backend.py`, `tools/provider_smoke.py`, config validation and
  docs. Never silently substitute CPU/CUDA/OpenVINO/DirectML.
- Recording prefers FFmpeg/PyAV stream copy; OpenCV re-encode (`mp4v`) is an
  explicit fallback and Diagnostics/doctor must warn. Recording workers own
  their subprocesses, cleanup and segment indexing; storage cleanup never runs
  on capture/display threads. Do not package GPL FFmpeg/libx264 builds.
- Notification channels must validate destinations, redact secrets, honor
  cooldowns/routing/quiet hours, return explicit disabled/unavailable reasons,
  and keep disabled channels from making network calls. Use localhost-only
  integration tests where applicable and never call real external services in
  tests.
- ONVIF calls use Digest or WSSE SOAP with origin/redirect guards; treat
  discovery/profiles/PTZ as admin-authorized setup operations and audit them.

## 10. Coding conventions

- Python 3.12+ (`from __future__ import annotations`, type hints, `pathlib`,
  dataclasses/Pydantic, context managers). Match surrounding style; 4-space
  indentation, focused functions, clear names, early returns.
- Keep modules cohesive; avoid adding heavy dependencies to core/server/CLI.
  Import optional packages lazily inside the feature that needs them, and
  return a status/reason when missing.
- Never swallow exceptions silently on worker/network/security paths: log with
  structured `extra={"event": ...}` context, increment counters, or surface a
  visible degraded state. Cleanup-only `pass` is acceptable when the failure is
  genuinely non-actionable.
- Threads: use `threading.Event` stop signals, bounded joins/timeouts, daemon
  threads where existing code does, and short locks. Never hold a lock across
  blocking I/O or callbacks.
- CLI: argparse subcommands, exit code 0/1/2 consistently, `--json` where
  supported, human output on stdout and errors on stderr with `Vigil:` prefix
  and redaction. Never import Qt in CLI/server modules.
- HTML/CSS/JS: escape output, no inline styles/scripts, stable `data-*` hooks,
  no framework build step, keep assets offline/PWA-friendly.

## 11. Testing and verification

- Add/update tests for every bug fix, config field, route, migration, UI state
  or security boundary. Keep tests deterministic and offline; use `tmp_path`,
  fake sources/backends, port `0`/loopback sockets, and bounded waits.
- Markers in `pyproject.toml`: `gpu`, `models`, `gui`, `insightface`, `e2e`,
  `browser`. Model-backed tests must skip cleanly when models/package are
  absent; GUI tests skip/collect-ignore cleanly without PySide6.
- Do not fetch models, camera media, or network data during tests. Keep
  optional dependency tests isolated so `pytest -m browser` works without Qt.
- Required baseline before handoff: full `pytest -q` (or focused tests plus a
  clear note when environment limits apply), `pytest -m browser -q` for web/UI
  changes, `license_check.py` + JS syntax checks for frontend/packaging, and
  `tests/test_package.py` + `tests/test_docs_consistency.py` for version/docs.
- For UI changes, render/screenshot the affected pages (desktop and/or web),
  check dark/light where relevant, and inspect for clipping/overflow/focus/
  pressed states. `tests/browser/test_visual_review.py` covers key web pages;
  headless GUI tests can run with `QT_QPA_PLATFORM=offscreen`.
- Benchmark/scale tools produce evidence, not certifications: label synthetic
  runs honestly and never claim T1-T4/ONVIF/liveness gates without artifacts.

## 12. Documentation and release workflow

- `README.MD` is the project front page; `docs/README.md` is the
  documentation index (keep its links relative to `docs/`). `CONTRIBUTING.md`
  points contributors to `docs/development.md`; `docs/DESIGN.md` owns UI rules.
- Update docs whenever user-visible behavior, config, routes, setup, security,
  packaging or compatibility changes. Keep `CHANGELOG.md` and
  `docs/releases/<version>.md` factual, including verification evidence and
  remaining external gates/non-claims.
- Version bump files: `pyproject.toml`, `src/vigil/__init__.py`, `README.MD`
  badge/text, `CHANGELOG.md`, `docs/releases/<version>.md`,
  `packaging/vigil.iss`, `scripts/build_portable.ps1`,
  `scripts/build_installer.ps1`, fetch user-agent strings
  (`scripts/fetch_models.py`, `scripts/fetch_dataset.py`,
  `src/vigil/model_fetch.py`), `docs/packaging.md` defaults,
  `tests/test_package.py`, and `docs/` references. `tests/test_package.py` and
  `tests/test_docs_consistency.py` enforce parity.
- Release builds: `scripts/build_cpu.ps1 -Clean -Python <venv python>`,
  `scripts/build_portable.ps1 -Version <ver> -Force`,
  `scripts/build_installer.ps1 -Version <ver>`,
  `scripts/release_check.ps1 -BundlePath dist\Vigil -Seconds 8`. Installer
  requires Inno Setup 6. Verify frozen health/version/login, bundle inventory
  (CPU dlib/PyAV/ONNX/InsightFace/pywin32, no PIL, 0 weights), hashes and
  refreshed SBOM. Record real artifact sizes/hashes in release notes/docs.
- Keep installer unsigned/clean-VM signing and T1-T4/physical hardware/legal
  gates as explicit manual/open items; do not claim them passed without evidence.

## 13. Common change checklists

- **Config field:** model + `config.example.toml` + profile support + runtime
  apply/signature + vault/masking + tests + docs.
- **Web/API route:** `_routes` entry with permission + CSRF/validation +
  `_audit` + bounded DB reads + escaped HTML/static allowlist/CSP + tests for
  success/denial/404/bad input.
- **UI change:** read `docs/DESIGN.md`, reuse tokens/object names, keep layout,
  add accessible names/tooltips/focus states, render dark/light screenshots,
  run Qt/style/contrast tests and browser/GUI tests.
- **Model/provider:** registry/license/hash/size/HTTPS/fetch script +
  actual-provider status/fallback + shape/decoder tests + docs/licenses.
- **Schema change:** `SCHEMA_VERSION`, migration helper, pre-migration backup,
  Reader/store methods, upgrade test, restore/backup validation.
- **Storage/recording/restream:** preserve display/inference/capture isolation,
  bounded queues, cleanup/reaping, visible status/diagnostics, shutdown tests
  at 1/8/64+ cameras.
- **Notification channel:** config type + adapter + secret/vault/masking +
  routing/cooldown/retry + unavailable status + localhost integration test + docs.

## 14. Definition of done

- [ ] Change is focused, matches existing patterns, and preserves invariants.
- [ ] No secrets, credentials, biometric data, model weights, media or build
      artifacts are staged/committed.
- [ ] Tests added/updated and relevant suite(s) run with results recorded.
- [ ] Config/docs/CHANGELOG/release notes updated for user-visible changes.
- [ ] UI changes verified visually in the affected themes/viewports and follow
      `docs/DESIGN.md`.
- [ ] Version/packaging/release files are synchronized when releasing.
- [ ] No unverified claim, hidden degradation, or stale docs remain.
