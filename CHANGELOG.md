# Changelog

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
