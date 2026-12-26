# Changelog

## 3.3.2 (2026-12-26)

UI, branding and release-hardening refresh on top of 3.3.1. No schema or
config migration changes (config schema 2, SQLite v7).

### Changed

- **Neutral graphite UI:** desktop QSS and web CSS moved from blue-tinted
  dark/green chrome to neutral graphite surfaces, off-white/dark-neutral
  primary buttons, muted semantic accents and high-contrast grey/whitish
  hairlines around grids, tables, panels and video tiles.
- **Spacing, radii and interaction:** aligned desktop/web spacing to a 4px
  scale with consistent 8/12px radii; added clear hover, focus-visible,
  pressed and checked states; reduced desktop splitters to 4px and brightened
  live tile outlines while preserving the existing Frigate-style layouts.
- **UI bug fixes:** People add-person/form overlap, Models action-cell width
  and gaps, Zones & Rules toolbar/status spacing, toolbar checkbox alignment,
  desktop People threshold placeholder clipping and light/dark theme token
  cleanup.
- **Branding:** processed the supplied logo assets into transparent emblem and
  wordmark PNGs plus `.ico`/SVG/PWA icons; wired them into web sidebar/login,
  desktop rail, first-run wizard, tray/window icons, PyInstaller executable,
  Inno Setup installer, package data, README and refreshed docs.
- **Re-published fixes:** versioned static URLs and `no-cache` headers (plus a
  service-worker cache bump) stop stale 3.3.1 CSS from loading against new HTML;
  desktop Diagnostics keeps scroll position across auto-refresh; desktop list
  selection is inset/rounded and the rail emblem is spaced below the toggle.
- **Screenshots/docs:** README now uses a fresh desktop Live grid running the
  four `data/live-videos/` clips with simultaneous `Unknown` and `Resident`
  overlays, plus new Events, People and Models screenshots; synced release
  notes, capability matrix, platforms, dependencies, security scope,
  development/packaging docs and `docs/DESIGN.md`.

### Verification

- Full environment `pytest -q`: **789 passed, 4 skipped** (1 no-CUDA HOG probe
  + 3 POSIX file-mode tests); browser suite **3 passed**.
- License check **22 components / 7 model notices**; SBOM regenerated; JS
  syntax checks pass.
- Frozen bundle **580.3 MB** (CPU dlib, PyAV, ONNX Runtime, InsightFace,
  pywin32, **no PIL**, **0** `.onnx`/`.dat`); frozen GUI served `/api/health`
  `3.3.2` and `/login` 200; `release_check.ps1` passed all checks.
- Portable `Vigil-portable-3.3.2.zip` 250.1 MB SHA256
  `E7B086A3834C381F49EFF3F014D0791C2BC68C00052766FD1E97C161709E6044`;
  installer `Vigil-3.3.2-setup.exe` 177.2 MB SHA256
  `44D1F94EAD66A199F881CFC3B4D583C71B47F1CA5224BC67389A358CA25AA09E`;
  source zip generated from annotated `v3.3.2` tag + SBOM attached.
- Remaining external gates unchanged: T1-T4 reference-hardware soaks, physical
  ONVIF/PTZ/hardware decode, validated liveness model, signed clean-VM
  installer/service boot, local Docker daemon unavailable (CI buildx covers),
  legal review.

## 3.3.1 (2026-12-25)

Polish and release-blocker fix release on top of 3.3.0. No schema or config
migration changes (config schema 2, SQLite v7).

### Fixed

- **Desktop first run:** launching `Vigil.exe` without an admin opens a Qt
  first-run wizard (username/password, local Web UI on, continuous recording
  on, biometric face recognition off unless explicitly opted in) and saves the
  config. No CLI setup is required for the packaged desktop app.
- **Web launch is obvious:** desktop top bar **Open Web UI** button
  (`Vigil.exe --web` opens the browser after startup) and installer Start-menu
  shortcut `Vigil (Web UI + Desktop)`. The embedded web server keeps serving
  while the app runs in the tray.
- **Setup password input:** interactive `vigil-cli setup` now uses a custom
  masked prompt that prints `*` for each typed character on Windows consoles
  (backspace/Ctrl+C handled) with a non-TTY stdin fallback; `--password` and
  `--non-interactive` remain supported.
- **Desktop visual design:** Frigate-style slim icon rail, top bar, rounded
  cards/inputs/tables, updated Live video tiles with rounded clipping and pill
  overlays, Events snapshot-card gallery with Alerts/Detections/Motion metric
  pills (hidden accessible table preserved), keeping the existing palette.
- **go2rtc/WebRTC:** `/restream/<camera>/...` now tunnels WebSocket upgrades
  (real `101 Switching Protocols` and signaling relay) instead of returning
  501, with same-origin checks and cookie/hop-header stripping. Real go2rtc
  v1.11.0 was fetched, its `/stream.html` loaded through Vigil, and
  `/restream/front/api/ws?src=front` relayed signaling JSON. Fixed
  `scripts/fetch_go2rtc.py` to extract the actual
  `go2rtc_windows_amd64.exe` archive member. When `restream.public_host` is
  set, generated go2rtc config binds WebRTC media on `0.0.0.0:<port>` and adds
  an ICE candidate; API/RTSP remain loopback-only.
- **Pillow advisory:** PyInstaller now excludes `PIL`; the shipped bundle has
  no Pillow files and `release_check.ps1` enforces it. Full developer
  environments with optional `insightface` still report Pillow 13.0.0
  `CVE-2026-137940` (no fixed release); the artifact is not exposed to it.
- **dlib:** dlib 20.0.1 built/installed locally (CPU-only) and is collected in
  the Windows bundle; previously skipped dlib tests now run locally.
- **CI failures:** platform-aware FFmpeg test paths, tomlkit 0.12 config
  delete/empty-array/None handling, `tests/gui` collection ignored cleanly
  without PySide6 for browser-only jobs, and `onnx` added to the `dev` extra
  for synthetic provider smoke. Added regression tests for all of these.

### Verification

- Full environment `pytest -q`: **786 passed, 4 skipped** (1 no-CUDA HOG probe
  + 3 POSIX file-mode tests; dlib installed).
- License check **22 components / 7 model notices**; SBOM regenerated; JS
  syntax checks pass.
- Frozen bundle **578.2 MB** with CPU dlib, PyAV, ONNX Runtime, InsightFace,
  pywin32, **no PIL**, **0** `.onnx`/`.dat`; frozen GUI served `/api/health`
  `3.3.1` + login 200; `release_check.ps1` passed all checks.
- Portable `Vigil-portable-3.3.1.zip` 247.9 MB SHA256
  `C2CAB7A433330FFD6EC5DDC3A3E17D8F0C5D6F9CA005E5D9C21DAFB45BADACDA`;
  installer `Vigil-3.3.1-setup.exe` 174.9 MB SHA256
  `EE5DBEA00A4F1FF2F3699012EEE41AE04B1AF6511EA7CCAECF01CD68828410CF`;
  source zip generated from annotated `v3.3.1` tag + SBOM attached.
- Remaining external gates unchanged: T1-T4 reference-hardware soaks, physical
  ONVIF/PTZ/hardware decode, validated liveness model, signed clean-VM
  installer/service boot, local Docker daemon unavailable (CI buildx covers),
  legal review.

## 3.3.0 (2026-12-25)

"Batteries-included NVR" release delivering the locally-actionable v3.3-v3.6
competitive-plan work. Keeps the Python 3.12-3.14 and config schema 2
compatibility floor; SQLite schema is v7 with an automatic private
pre-migration backup. Existing 3.1.0/3.2.0 configs and databases upgrade in
place. No model weights, GPL FFmpeg/libx264 builds or NVIDIA runtime DLLs are
bundled.

### Added

- Default media stack: Docker installs Debian `ffmpeg` and defaults to
  `[record,onnx,mqtt]` extras; the Linux installer installs `ffmpeg` plus those
  extras; Windows setup/build scripts include record/onnx/mqtt (plus optional
  gui/winservice/insightface). Added `record.ffmpeg_bin`, media resolution and
  PyAV/PySide6 status, and a `diagnostics.media`/`vigil doctor` media report.
- License-gated model manager share (`vigil/model_fetch.py`), pinned InsightFace
  `buffalo_s`/`buffalo_sc`/`buffalo_l` archive sizes/hashes, Web Models page
  and `/api/models*`, CLI `vigil models list/verify/fetch/remove`, and frozen
  `vigil-cli.exe` console companion in the PyInstaller bundle.
- Gated stream-copy recording: motion/event modes retain the selected
  FFmpeg/PyAV copy backend, gate cached segments with pre/post-capture activity
  windows, retain boundary-overlapping segments, persist `has_motion`/
  `has_event` flags (`RecordingStore.mark_flags`), and report the OpenCV
  re-encode (`mp4v`) fallback explicitly.
- Web management UI refresh retaining the existing palette: sidebar/topbar
  density, camera edit/delete/test, people edit/photo delete, unknown-cluster
  crops, user edit/delete and API-key revoke, notification channel CRUD and
  test-send with destination-bound secret masking, Settings Essentials and
  Advanced TOML tabs preserving includes/profiles/secrets, and a `/zones`
  canvas polygon/line editor with zone geometry validation, rules CRUD, RBAC,
  CSRF, audit and live config reload.
- Authenticated same-origin restream proxy (`src/vigil/web/restream_proxy.py`):
  relative `/restream/<camera>/...` URLs,
  loopback-only upstream, allowlisted paths/headers, traversal and blocked-API
  rejection, same-origin checks, cookie/hop-header stripping, honest `501` for
  WebSocket upgrades with MJPEG fallback; `restream.public_host` and pinned
  `scripts/fetch_go2rtc.py` (v1.11.0).
- Optional Windows service support: `winservice` extra (`pywin32`),
  `vigil service install/uninstall/start/stop/status/run`, Inno Setup optional
  service task/cleanup, and CLI/service tests.
- Real FFmpeg rawvideo decode source (`video/ffmpeg_source.py`) with explicit
  hardware modes, credential-redacted argv/reporting, stderr decoder evidence
  and honest OpenCV fallback; `tools/decode_probe.py`; class-aware stable
  `ObjectTracker` IDs with per-track event dedupe and `tools/object_benchmark.py`.
- ONVIF WS-Security UsernameToken (`auth_mode="wsse"`, PasswordText and
  PasswordDigest), discovery dedupe and `tools/onvif_probe.py`; synthetic
  ONNX Runtime provider smoke (`tools/provider_smoke.py --synthetic`);
  `tools/rtsp_farm.py`; `tools/soak_test.py --tier` duration gates.
- Per-user TOTP/2FA (RFC 6238 SHA1/30 s/6 digits, +/-1 window, replay
  prevention, encrypted secret via vault or FERNET key file, single-use hashed
  recovery codes) with login second-factor prompt, enrollment/confirm/disable/
  recovery APIs and UI controls; schema v7 migration with private pre-migration
  backup; `api.allowed_hosts` Host-header validation for non-loopback listeners.
- Liveness honesty: reports `validated: false` with optical-spoofing caveat;
  no liveness model shipped or claimed. Capability matrix, release/roadmap
  notes, report index, refreshed visual-review screenshots, Playwright browser
  E2E + visual-review tests and browser/provider CI jobs.

### Security

- TOTP secrets are never stored in plaintext; replay of a consumed TOTP step or
  recovery code is rejected; second-factor failures use the existing login/IP
  limiters. `api.allowed_hosts` blunts DNS rebinding on non-loopback listeners.
- Restream proxy never exposes arbitrary upstream hosts, cookies, `Set-Cookie`
  or hop-by-hop headers; cross-origin/`Sec-Fetch-Site` requests, traversal,
  absolute URLs and config/exec/log/discovery endpoints are refused.
- Zone/rule CRUD validates geometry/model constraints before writing, preserves
  includes/profiles/schedules/secrets, requires CSRF and `cameras.edit`/
  `settings.edit`, and audits mutations. Existing channel destination-bound
  secret masking and RBAC remain enforced.

### Verification

- Full environment `pytest -q`: **769 passed, 8 skipped** (Python 3.12.10,
  PySide6 6.12.1, PyAV 19.1.0, ONNX Runtime 1.32.0, InsightFace 2.2,
  OpenCV 5.1.0, cryptography 51.0.1, pywin32 312, Playwright 1.66.1; dlib
  absent so optional dlib tests skip). Browser flows and browser rule-editor E2E
  pass.
- License check: **21 components / 7 model notices**; SBOM regenerated
  (`dist/vigil.sbom.cdx.json`); JS syntax checks passed. Full face-capable
  `pip-audit --strict` reports only **Pillow 13.0.0 CVE-2026-137940** (no fixed
  version available; transitive via optional InsightFace/scikit-image chain).
- Windows artifacts: bundle 584.4 MB with `Vigil.exe`/`vigil-cli.exe`, PyAV,
  ONNX Runtime, InsightFace/pywin32 packages and **0** `.onnx`/`.dat`; portable
  `Vigil-portable-3.3.0.zip` 252.8 MB SHA256
  `D9BD78BBF2C3E00C80B25ABF8BB430C43613365CB80BB90DBE6B6E98433A3250`;
  installer `Vigil-3.3.0-setup.exe` 177.6 MB SHA256
  `6ABD0EEBAFE5E0DBE19857EF09CEE356328ACAB70E77B168F3DA89195751A304`;
  `scripts/release_check.ps1` passes all checks. Installer unsigned and
  clean-VM/service boot remains manual.
- Docker local daemon still unavailable on this host (named-pipe
  `Internal Server Error`); CI builds amd64/arm64 via buildx/QEMU. Direct go2rtc
  fetch from this host hit an OS trust-store SSL error; MJPEG/proxy flows tested.
- External gates remain open: T1-T4 1h/24h reference-hardware certifications,
  physical multi-vendor ONVIF/PTZ and hardware decode runs, validated liveness
  model, signed installer/clean-VM run, legal/counsel review, and optional
  Pillow advisory exposure review.

## 3.2.0 (2026-12-25)

Security-hardening, usability and release-maintenance update built on the
3.1.0 P0 completion milestone. No core P0 feature was removed; the
compatibility floor remains Python 3.12-3.14, schema v6 and config schema 2,
so existing 3.1.0/3.0/2.3 configuration and databases upgrade in place with a
pre-migration backup.

### Security

- Notification-channel vault references are channel/profile-scoped; a channel
  can no longer resolve camera credentials or the embedding encryption key.
- Cookie headers and profile-scoped channel secrets are masked and vaulted;
  config GET/TOML rendering is read-only on the vault; `SecretStore` is locked;
  changing a channel destination requires re-entering masked secrets; URL
  query/userinfo secrets are redacted in config views.
- Login limiter pruning no longer resets all counters under many usernames;
  password inputs are capped at 1024 bytes; added a per-IP failure budget.
- HTTP rejects unsupported `Transfer-Encoding`, closes connections on
  framing/body errors, adds a 30 s handler timeout and 256-worker cap, hides
  the Python server version suffix, and sets Secure cookies/HSTS behind TLS or
  trusted proxy HTTPS.
- Notification redirects must stay same-origin and HTTPS; model/dataset
  downloads use HTTPS-only redirect handlers; proxy-aware first-run setup
  refuses proxy headers/`trust_proxy` and requires `api.setup_token`.
- Backup validation requires core tables and a valid schema version; snapshot
  retention and deletion are confined to the snapshots root; last-admin
  invariant is enforced in the database transaction; scoped API keys cannot
  create keys, manage administrators or change auth/API exposure config.
- ONVIF discovery/profiles, camera tests and backup download are audited; CLI
  config set/unset routes through the vault-aware save path; JSON-quoted
  secrets are redacted; model verification refuses unpinned registry entries.

### Performance and reliability

- Clip redaction uses a separate lazy offline backend (never the live
  inference lock), a fast mosaic fallback, bounded concurrency (2) and proper
  capture/writer cleanup; no full-frame Gaussian blur on face-free frames.
- Added a recording interval index `(camera_id, end_ts, start_ts)`; storage
  orphan sync streams pages, retention caches per-camera config, and
  quota/free-space deletion batches oldest rows with one total-bytes compute.
- Recording managers subscribe to bus activity only for motion/event modes and
  unsubscribe on stop; SSE HEAD subscriptions no longer leak; MJPEG caches by
  frame identity and skips unchanged frames; `/api/recordings` defaults to the
  newest 500 segments; snapshots stream from disk; static assets cache bytes
  and cache headers.
- Capture passes OpenCV open/read timeout parameters, closes failed sources,
  checks stop after read and bounds `state_history`; quality gating skips
  Laplacian work for too-small/non-embedding faces.

### Usability and documentation

- `vigil setup` stores secrets in the same `--data-dir` root as the database
  and prints concrete next steps (web UI URL, camera/recording/doctor).
- New `docs/real-world-usage.md`: setup-to-exploitation playbooks for Windows
  desktop, headless Linux, systemd and Docker, configuration/secrets/backup
  runbooks, honest market-segment fit (home/small office/clinic/retail/etc.)
  and explicit non-claims.
- New `docs/notifications.md` (channels, routing, quiet hours, Home Assistant
  example, URL safety) and `docs/security-review.md`.
- Architecture (threads/processes/schema v6), platform/macOS launchd,
  supported-version table, local-first/network claims, example-config face
  opt-in, packaging defaults 3.2.0, licence bundle (NanoDet notice + 7 model
  notices), issue templates and historical baseline labels aligned.
- CI builds linux/amd64 + linux/arm64 Docker images with buildx/QEMU, adds a
  minimum-constraint dependency job and Ubuntu 26.04 arm64 container coverage.
- Added `docs/releases/3.2.0.md` release notes and updated comparison/honesty
  material; zero broken relative Markdown links.

### Verification

- Legacy Python 3.9.23: 705 passed, 3 skipped; clean Python 3.12 and 3.14:
  693 passed, 15 skipped each (paho-mqtt installed for real MQTT socket test).
- ChokePoint re-validation with default `buffalo_s` and dlib CNN: InsightFace
  P1E 298/300, 100% top-1, EER 1.17% @ 1.06; P1L 300/300, 100% top-1, EER 0%
  @ 0.99; held-out video 155/155 known correct, 0/145 unknown as known (9
  uncertain), 0/63 live unknowns as known, 10 zero-drop streams at 5 FPS.
- 8-camera 60 s synthetic soak passed (208 segments, 0 gap, 0 errors, steady
  RSS -1.12%); core benchmark within budget; license check 18 components /
  7 model notices; SBOM regenerated; `pip-audit --strict` clean; JS syntax OK.
- Windows 3.2.0 bundle/portable zip/installer rebuilt and checked with
  `scripts/release_check.ps1`; Docker daemon was unavailable on the final
  host (see `docs/competitive-plan.md` §13.7); external hardware/soak/legal
  gates remain as recorded.

## 3.1.0 (2026-12-25)

### Added

- Per-camera hardware-decode selection (`auto/none/nvdec/qsv/vaapi/d3d11va/
  videotoolbox`) passed as OpenCV capture open parameters with honest actual
  mode/fallback reporting in capture stats and diagnostics; `ffmpeg -hwaccels`
  reported by `vigil doctor`.
- Optional loopback-only go2rtc sidecar (`[restream]`), generated private
  config, lifecycle/status APIs, camera restream endpoint and Live-page
  WebRTC/MSE link; MJPEG remains the universal fallback.
- Verified SQLite backup create/list/verify/restore (CLI `vigil backup ...`,
  web/API restore staged for the next app/server startup with a consistent
  pre-restore safety backup including WAL data, and pre-migration backups).
- Event clip endpoint `GET /api/events/<id>/clip` using configured pre/post-roll
  with optional redaction; playback timeline zoom, segment/event markers,
  click-to-play and clip export form in the web UI.
- PWA manifest, service worker (root scope, network-first shell, offline
  navigation fallback), icon and theme metadata.
- Calibration report API `GET /api/calibration/report`, web link and
  `vigil people calibration [--json] [--output]` (no embedding vectors).
- Audited `nanodet_plus_m_1_5x_416` object model registry entry (Apache-2.0,
  pinned SHA256/size, license notice, user-fetched only), NanoDet preprocessing
  and decoder handling ONNX Runtime's 6-output export order and stride-64
  head; detection default model switched to the audited NanoDet entry.
- `Scale Soak` workflow with runner/seconds inputs and least-privilege token.
- Periodic backup scheduler (`[backup]` enabled/interval_hours/keep), old-copy
  pruning, status in diagnostics, and tests.
- Playback scrub slider with seek/play, clickable event markers and segment
  seek tracking; ONVIF discovery/profile lookup and hold-to-move PTZ controls
  on the Cameras page.
- ONNX Runtime provider runtime discovery so `onnxruntime-openvino` finds the
  installed `openvino` native library directory on Windows; expanded face
  device selection to `auto/cpu/cuda/cuda:N/openvino/directml/dml/coreml/rocm/
  xnnpack` with honest CPU fallback notes.
- Optional `[mqtt]` extra (`paho-mqtt>=2.0`) and real localhost MQTT/SMTP
  integration tests; license inventory now lists paho-mqtt and cryptography
  requirement `>=50,<52`.

### Changed

- Pending restores apply explicitly during GUI/server startup before any
  database connection opens; CLI commands opening a database do not swap the
  live database underneath a running server.
- go2rtc config escapes Windows paths/filters cleanly; failed starts and stops
  clean up private credential-bearing config files and reap child processes.
- 80-class COCO labels cover the full NanoDet label range.
- camera shutdown signals all capture/motion workers before joining with one
  shared deadline (no per-camera timeout warnings at 64-128 cameras).
- Local-file FFmpeg recording is paced with `-re`; segment end timestamps use
  file mtime so keyframe-aligned segments do not create false continuity gaps;
  active-segment finalize retries do not spam logs; force-finalize waits for
  killed FFmpeg before moving files.
- Soak evaluation uses post-warmup steady-state RSS growth (reports both raw
  start-to-end and steady metrics) and reads the segment index after shutdown.

### Verified locally

- Full suites: legacy Python 3.9 env 701 passed, 3 skipped (POSIX-only); clean
  Python 3.12.10 venv 689 passed, 15 skipped; clean Python 3.14.0 venv 689
  passed, 15 skipped (optional dlib/InsightFace model tests skip when those
  packages/models are absent). Includes offscreen GUI/e2e and real socket tests.
- Provider matrix: CPU and CUDA ONNX inference ok; DirectML (1.24.4) ok;
  OpenVINO (1.24.1 + openvino 2025.4.1) ok; dlib CUDA/cuDNN available.
  CoreML/ROCm platform-unavailable here; XNNPACK not available; TensorRT listed
  but no runtime tested.
- Real InsightFace `buffalo_sc` pack: CPU ready/can_embed, `auto` selected CUDA
  on RTX 3050; blank frame returned no faces.
- Real NanoDet-Plus 1.5x 416 ONNX on CUDA: 5 detections on a street test image
  (person 0.775, bus 0.642, 3 persons 0.37-0.49), 10.2 ms p50 / 10.8 ms p95.
- Real go2rtc Windows binary started on loopback via `Go2RtcManager`, parsed
  the generated Windows-path config, served `/api/streams`, and stopped with
  config cleanup.
- Synthetic 8-camera 120 s soak passed: 408 segments, 0.0 s max gap, 4,646
  inference frames, 17 startup queue drops, 0 errors, 0.9% CPU, steady-state
  RSS growth -0.14% after 10 s warmup (peak 150.5 MB). 32/64/128-camera short
  record-only smokes passed with 0 gaps/errors, 16.8/46.1/64.9% CPU and
  124/124/140 MB RSS. These are short synthetic smokes, not T1-T4
  certification.
- Docker verified both locally after the host WSL repair (`docker build -t
  vigil:local-verify .`, container `/api/health` `{"ok": true, "version":
  "3.1.0"}`, `uid=10001(vigil)`, `docker compose config`) and in GitHub Actions
  on a real Ubuntu runner (`docker-build` + health smoke). Linux/arm64
  headless, Linux GUI, Windows Python 3.12/3.13/3.14, and InsightFace jobs were
  run in CI; final run all 18 jobs green.
- Two virtual ONVIF HTTP devices exercised over real localhost HTTP; real
  localhost MQTT 3.1.1 and SMTP socket deliveries both passed.

### Known gaps (not fixed in 3.1.0)

- Certified T1/T2 1-hour 4MP/15 FPS runs and T3/T4 24-hour soaks on reference
  hardware; physical ONVIF camera/PTZ interop; macOS/CoreML/VideoToolbox and
  Linux/AMD ROCm real hardware; Windows clean-VM click-through and code
  signing; optional liveness model weights and legal-counsel review of
  model/compliance terms (local and CI Docker passed; arm64 Docker image build
  not run). Do not claim certified 64-128 camera parity until those published
  results exist. See `docs/competitive-plan.md` section 13.5 and
  `docs/development.md`.

## 3.0.0 (2026-12-25)

NVR/API milestone implementing the competitive plan's WS1-WS10 code and tests.
Full market parity is not claimed; see `docs/competitive-plan.md` section 13.

### Added

- Independent per-camera recording workers (system FFmpeg/PyAV stream copy,
  OpenCV fallback), 10 s segments, retention days, size/free-space cleanup,
  orphan sync, range streaming, clip export and redaction.
- Local stdlib web UI and REST API: first-run setup, scrypt auth, sessions,
  CSRF, rate limiting, admin/operator/viewer RBAC, API keys/scopes, audit log,
  MJPEG live/snapshot endpoints, playback, events/people/clusters/cameras,
  settings, notifications, diagnostics, metrics, users, audit, backups.
- ONVIF WS-Discovery, Digest SOAP client, profiles/stream URI resolution,
  basic PTZ, and main/sub/third stream configuration.
- Notification channels: SMTP (verified TLS), webhook HMAC, ntfy, Telegram,
  optional MQTT/HA discovery, retries, routing filters, quiet hours and
  delivery log.
- Optional license-gated ONNX object detection, person-gated faces, zone/
  enter/leave/loiter/line/count rules and model manager CLI/registry.
- Batched embeddings, optional liveness hook, unknown-cluster review/merge/
  split/promote/delete CLI+web+API, DSR export/delete, embedding/cluster
  encryption at rest and `vigil setup` face opt-in wizard.
- Config schema v2 (backwards compatible TOML): includes, env overrides,
  profiles, schedules, per-camera overrides, rules and new CLI commands
  (`config get/set/unset/diff/migrate/export/import`, `models`, `clusters`,
  `sizing`, `licenses`, `sbom`, `setup`).
- License inventory, CycloneDX SBOM, compliance starter templates, comparison
  table, sizing calculator, provider/scale/soak tools, extended `vigil doctor`,
  Dockerfile/compose, macOS experimental script and CUDA opt-in bundling.

### Changed

- Python support is now 3.12-3.14 (3.9/3.10 dropped; 2.3.0 was the last 3.9
  release). Packaging defaults and docs updated for 3.0.
- dlib prefers the CC0 5-point landmark model with legacy 68-point fallback.
- New schema v6 tables (recording segments, users, sessions, API keys, audit);
  existing databases upgrade in place.
- NVIDIA runtime DLLs are no longer bundled by default until redistribution
  terms are verified.
- Configuration save validates before mutation, masks/vaults secrets, and
  preserves includes for CLI edits.

### Security

- Session/API-key hot-path writes throttled; web body limits, CSRF, security
  headers, path-safe media ranges and proxy handling hardened.
- Outbound URL validation blocks metadata/link-local targets and caps
  responses; SMTP verifies certificates; ONVIF refuses foreign service origins
  and redirects; cluster endpoints never expose embedding vectors.

### Known gaps (not fixed in 3.0.0)

- No verified T1-T4 64-128 camera soak or hardware provider matrix; no real
  ONVIF camera/PTZ hardware verification; no Docker/installer build in this
  environment; no WebRTC/HLS/MSE restream; no audited object/liveness model
  weights; hardware decode acceleration is status/config only; backup restore
  and full timeline UI polish are pending. See `docs/competitive-plan.md`
  section 13.

## 2.3.0 (2026-12-24)

### Added

- Optional InsightFace recognition backend built on SCRFD + ArcFace ONNX
  models (`buffalo_s` default, `buffalo_sc` compact and `buffalo_l`
  high-accuracy packs) running alongside dlib.
- Model-aware thresholds (`insightface_*` settings), 512-d embeddings stored
  under `insightface_<pack>` model ids, and live backend/gallery switching
  with atomic worker activation and tracklet reset.
- Verified InsightFace model fetcher with HTTPS-only downloads, pinned archive
  SHA256/member sizes, atomic replacement, `--show-license`, explicit
  `--accept-license` acceptance, and a `MODEL.LICENSE.txt` notice in each pack.
- Local-only model resolution with adaptive SCRFD input sizes, weak-reference
  landmark caching, embedding region fallback, CPU/CUDA/mixed provider
  reporting, hard CUDA-failure CPU retry, and quiet ONNX Runtime loading.
- CUDA cuDNN `HEURISTIC` search + warmup for fast startup and reloads.
- Recognition benchmark, four-camera backend probe option, held-out
  validation tool, and non-face/known-unknown/stream-capacity regression tests.
- InsightFace settings, diagnostics provider/model fields, setup script
  `-WithInsightFace`/`-AcceptInsightFaceLicense`, and Linux installer
  `--insightface` flags.

### Changed

- Settings saves that reload the face backend now run off the Qt GUI thread.
- Calibration thresholds are evaluated on a 2-decimal grid at the exact
  reported values.

### Removed

- Stale legacy `requirements.txt`; the package metadata is authoritative.

## 2.2.0 (2026-12-23)

### Added

- Custom person roles managed from the People page and `vigil roles
  list|add|update|delete`, with an optional alert flag per role.
- High-contrast structural borders for fields, panels, tables, grids, splitters,
  and video tiles without changing the palette values.
- Live grid placeholder cells when no cameras are enabled, a Columns selector,
  and live updates for camera renames and Events camera filters.
- `motion.preroll_s` support through a bounded pre-trigger frame buffer.
- Alerts-only Events filter, including strangers, uncertain faces, watchlist
  people, and alert roles.
- Schema version 4 with role storage and additional database indexes.
- Community files: license, code of conduct, contributing guide, security
  policy, accessibility statement, issue templates, and pull request template.
- `tools/core_benchmark.py` and `docs/performance-review.md`.

### Fixed

- Every settings section field is present in the Settings page and takes effect
  live or is documented as a next-launch setting.
- `face.min_face_px` now filters live detections, and `preroll_s` preserves
  frame coordinates for tracking and overlays.
- Display FPS changes apply to existing tiles, log level and retention apply at
  runtime, and lowering event retention triggers pruning immediately.
- Capture configuration updates are synchronized with the capture thread.
- Camera rebuilds clear queued frames and reset inference tracklets before new
  capture threads start.
- Batch database writes roll back failed batches and retry records without
  losing valid events or moving event end times backwards.
- Settings save validates before mutation and restores sections if writing
  fails.
- Gallery scoring, database writes, display frame handling, and avatar
  rendering were optimized; in-memory caches are bounded.

## 2.1.0

- Linux headless server installation, systemd unit, CLI management commands,
  and compatibility certification.
- Security hardening across permissions, secret storage, log redaction,
  download integrity, archive handling, CSV export, and packaging.

## 2.0.0

- PySide6, dlib, OpenCV, and SQLite rewrite of the earlier tkinter prototype.
- Motion-gated recognition, tracklet voting, stranger grouping, live grid and
  single view, event log, people gallery, diagnostics, and latency tests.
