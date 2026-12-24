# Changelog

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
