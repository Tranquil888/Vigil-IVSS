# Changelog

## 3.1.0 (2026-12-25)

P0 software-completion update after the 3.0.0 NVR/API milestone. Validation
now includes clean Python 3.12/3.14 suites, CPU/CUDA/OpenVINO/DirectML ONNX
inference, real NanoDet and InsightFace model packs, real localhost MQTT/SMTP
sockets, a real go2rtc binary, synthetic 8-camera soak and 32/64/128-camera
smokes, a GitHub Actions Docker build/healthcheck, and a built Windows
portable/installer pair. Certified 1-hour 4MP/T1, 24-hour T3/T4 soak, physical
ONVIF hardware, macOS/CoreML, and legal review remain external gates. See
`docs/competitive-plan.md` section 13.5.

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
