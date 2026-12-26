# Vigil competitive plan: open-source NVR and PC-based NVR scale

Status: v3.3.2 UI/branding/release-hardening refresh
(26 December 2026) on top of the 3.3.1 desktop/web polish and 3.3.0
"batteries-included NVR" release and the v3.1.0 P0 software feature completion
update.
Section 13.5 records the completed P0 software items and the verification
evidence available in this environment, including CI Docker build/healthcheck
and built Windows bundle/portable/installer artifacts. Certified 1-hour 4MP
T1/T2 runs and 24-hour T3/T4 soaks on reference hardware, physical ONVIF
camera testing, macOS/CoreML hardware, clean-VM click-through/signing and
legal review remain external verification items; do not claim certified
64-128 camera parity until those are published. Constraint: Vigil stays free, open source (MIT), non-profit,
local-first. No paid-tier features, no cloud business, no telemetry.
"Commercial PC-based NVR scale" means matching the capability and
single-server scale of products such as Blue Iris, Nx Witness and Synology
Surveillance Station, not selling them.

This plan builds on the existing code and conventions (see
[architecture](architecture.md), [DESIGN](DESIGN.md), [InsightFace](insightface.md),
[performance review](performance-review.md)). It does not propose a rewrite.

## 1. Verified baseline

### 1.1 What already exists and is worth keeping

- Engine: one process, capture supervisor per camera, motion worker,
  bounded drop-oldest inference queue, single inference worker, tracklet
  voting, unknown visitor grouping, SQLite WAL with single writer, encrypted
  camera secrets, desktop Qt UI and headless Linux/SIGTERM/SIGHUP host sharing
  one `AppContext`.
- Invariants that must survive this plan: display only reads `LatestFrame`;
  inference queue drops oldest; snapshot/DB writes never sit on the display
  path; missing model/GPU/pack degrades instead of crashing; secrets and
  embeddings never reach logs; every config field actually applies or is
  documented as next-launch.
- Measurement culture: latency harness, burned-clock e2e latency test,
  recognition benchmark, held-out validation, capacity model, 515 tests.
- Experimental-but-working face recognition: dlib HOG/CNN + ResNet 128-d or
  optional InsightFace SCRFD + ArcFace 512-d (`buffalo_s` default), calibrated
  thresholds in `docs/calibration.md`.

### 1.2 Verified externally (December 2026)

| Fact | Verified source | Consequence |
|---|---|---|
| Frigate is at 0.18 (not 0.16). MIT. Face recognition is built in: `small` FaceNet on CPU, `large` ArcFace on GPU/NPU; temporal voting weighted by face area. Face recognition is off by default. | docs.frigate.video/configuration/face_recognition | Vigil's "ArcFace advantage" is no longer unique; calibration, per-person thresholds, unknown grouping and privacy/UX remain differentiators to sharpen. |
| Frigate detectors: CPU, Coral, Hailo-8, OpenVINO, ONNX, Metal/Apple Silicon client, TensorRT/Jetson, Rockchip RKNN, AXERA, MemryX, Synaptics; multiple detectors allowed. | docs.frigate.video/configuration/object_detectors | Hardware breadth is now table stakes for the open-source segment. |
| Frigate recording: stream-copy 10 s MP4 segments, continuous/motion/alert retention modes, pre/post capture, export with FFmpeg args, disk-space emergency deletion, timeline/History/Explore views. | docs.frigate.video/configuration/record | Vigil needs recording, retention modes, timeline and export before anything else. |
| Frigate video decode presets: VAAPI, QuickSync, NVENC/NVDEC, Jetson, Rockchip; no CPU fallback for explicit hwaccel args. | docs.frigate.video/configuration/hardware_acceleration_video | Decode acceleration must be selectable per camera/global with honest fallback reporting. |
| Frigate OSS has no paid lock-in, but Frigate+ costs $50/yr for fine-tuned models. | frigate.video/plus/ | Vigil can compete on "all face/recognition features free, no account, no paid model tier"; do not build paid tiers. |
| Frigate requires CPU with AVX+AVX2 for face recognition. | Frigate face recognition docs | Document Vigil's own CPU baseline and detect AVX2 support (or provide non-AVX fallback). |
| Blue Iris 6.1.9.5 (24 Dec 2026): up to 128 cameras, built-in AI (Windows.ML, OpenVINO, NVIDIA Tensor Cores), object classification/tracking/counting, facial recognition, ALPR, PTZ autotracking, H.265 direct-to-wire, hardware decode/encode (QSV/OneVPL, NVENC, DXVA2, D3D12), HTTPS server, MQTT, ONVIF event sharing, timeline playback/export, push notifications, browser UI3, iOS/Android apps, ARM64 planned. | blueirissoftware.com update page | PC-NVR parity bar: 128 cameras, web + phone access, smart search, hardware decode/encode, 24/7 recording/playback. |
| Nx Witness: claims 4M+ managed devices, 150+ countries, SOC 2/ISO 27001/NDAA; Windows/macOS/Linux desktop, server, cloud connect, mobile apps, camera discovery, ONVIF/H.265, fail-safe Hive architecture, PTZ, in-camera analytics, encrypted connections, API/integrations. | networkoptix.com/nx-witness | Desktop and web/server split is expected; discovery, PTZ, encrypted remote access, reliability are expected. |
| PyAV 19.1.0: BSD-3-Clause, requires Python >=3.12, wheels bundle FFmpeg for Windows/Linux/macOS. | pypi.org/pypi/av/json | Python 3.9/3.10 cannot use current PyAV; use PyAV only on 3.12+ or use system FFmpeg subprocess. |
| `onnxruntime` 1.32.0: MIT, requires Python >=3.11, cp311-cp314 wheels for Linux x86_64/aarch64, macOS arm64, Windows x64/arm64. | pypi.org/pypi/onnxruntime/json | Current ONNX Runtime already drops Vigil's advertised Python 3.9/3.10 support. |
| `PySide6` 6.12.1: LGPL-3.0-only OR GPL-2.0-only OR GPL-3.0-only, requires Python >=3.10,<3.16. | pypi.org/pypi/PySide6/json | Qt is dynamically linked in wheels; LGPLv3 duties must be documented and tested; current README's Python 3.9 not supported by current PySide6. |
| `insightface` 2.2: code MIT, requires Python >=3.10; pretrained models remain **non-commercial research only**. 2.x adds liveness addon and PersonAnalysis. | PyPI JSON + github.com/deepinsight/insightface README | Non-commercial project use is compatible, but weights must stay user-fetched, never bundled, notices preserved. InsightFace 2.x compatibility is a separate decision. |
| `dlib-models` repo is CC0-1.0/public domain by Davis King, **except** `shape_predictor_68_face_landmarks.dat` is trained on ibug 300-W whose dataset license excludes commercial use (README explicitly says the model cannot be used in a commercial product). | github.com/davisking/dlib-models README | Replace the 68-point landmark model with `shape_predictor_5_face_landmarks.dat` (smaller and aligned with dlib's face-recognition example). Removes the only non-commercial dlib model and cuts ~90 MB. |
| `opencv-python-headless` wheels ship OpenCV (Apache 2.0) plus FFmpeg under LGPLv2.1; newer OpenCV 5.x wheels require NumPy 2 on Python >=3.9. | PyPI description | License notice/FFmpeg source offer required; NumPy <2 support conflicts with OpenCV 5 — choose and test the support range explicitly. |
| FFmpeg is LGPLv2.1+ by default, GPL if built with GPL components (e.g. libx264); distribution checklist requires notices/source. | ffmpeg.org/legal.html | Never ship a GPL-enabled FFmpeg/PyAV build; avoid x264; keep stream copy first. H.264/H.265 patent licensing is jurisdiction-specific (FFmpeg legal page warning). |
| go2rtc is MIT, supports RTSP/ONVIF input, WebRTC/MSE/MP4/HLS/RTSP output, many camera protocols, two-way audio, hardware-accelerated FFmpeg sources; its API is unauthenticated unless bound to localhost/filtered. | github.com/AlexxIT/go2rtc | Optional sidecar is a proven shortcut for restream/WebRTC/ONVIF; must be loopback-only/firewalled, never expose port 1984 blindly. |
| Python 3.9 (EOL 2025-10-31) and 3.10 (EOL 2026-10-01) are end-of-life; 3.11 is security-only to 2027-10; 3.12/3.13/3.14 supported. | devguide.python.org/versions | Move supported Python to 3.12-3.14; align with PyAV and modern ORT wheels. |
| EU AI Act Regulation (EU) 2024/1689 is in force; consolidated version 27/07/2026 exists (2026 amendments). | eur-lex.europa.eu CELEX:32024R1689 | Must re-read current consolidated text before finalizing compliance wording; product must avoid prohibited biometric practices and provide deployer notices. |

### 1.3 Not verified in this pass (must verify before building on it)

- NVIDIA CUDA/cuDNN runtime redistribution terms for bundling DLLs in the
  Windows bundle (current `build_cuda.ps1` copies them; safer default is not
  to redistribute).
- PyAV wheel FFmpeg configure flags (GPL-vs-LGPL components) and whether
  libx264 is inside; inspect wheel/source before shipping PyAV.
- ONNX Runtime 1.32 CUDA/cuDNN version requirements and DirectML package
  maintenance status; OpenVINO EP packaging (`onnxruntime-openvino` vs
  `openvino` extra); CoreML EP support in PyPI wheels.
- Blue Iris 6 and Nx Witness current official prices (public 2026 reviews
  show roughly $70-$100 one-time for Blue Iris; Nx is quote-based). Not
  needed for an open-source plan.
- Object-detector model licenses. Ultralytics YOLO (v5/v8/v11) and YOLOv9
  are associated with AGPL/GPL terms; do not bundle any detector weights
  until each model+dataset license is audited. Shortlist to audit: SSD
  MobileNet, YOLOX, RT-DETR/D-FINE, OpenCV Zoo models.
- ONVIF library choice and license (`onvif-zeep`, `wsdiscovery`, or a minimal
  in-house SOAP client) and real-camera interoperability.
- PyInstaller bootloader exception and Inno Setup redistribution terms
  (widely used, but record in the license inventory).
- EU AI Act 27/07/2026 amendment details (deadlines/obligations changed);
  take legal review before publishing compliance templates as legal advice.
- Whether `insightface` 2.x model packs and liveness addon change license or
  packaging behavior vs 0.7.3/1.x.
- Exact dlib 5-point model size and whether dlib 20.0.1 API for
  `get_face_chip`/`compute_face_descriptor` accepts 5-point shapes on all
  supported dlib builds (spike).

## 2. Segment examples to research from

| Segment | Examples to study | What to copy or beat | Licensing caveat |
|---|---|---|---|
| Open-source NVR | Frigate, ZoneMinder, Shinobi, Viseron, MotionEye, Agent DVR (free/paid), OpenNVR, lightNVR, camera.ui, Moonfire NVR, Bluecherry | Frigate: recording/retention/timeline, detector abstraction, MQTT/HA, WebRTC/HLS, detector hardware breadth. ZoneMinder: old-camera compatibility. Viseron: Python-native architecture. lightNVR/Moonfire: small-footprint recording. | Verify each dependency/model license; Frigate is MIT; Agent DVR is free/paid; some models AGPL/GPL. |
| Commercial PC-based NVR | Blue Iris 6, Nx Witness / Wisenet WAVE / DW Spectrum, Synology Surveillance Station, QNAP QVR Elite/Pro, Xeoma, SecuritySpy (macOS), Luxriot Evo, Axxon One, Macroscop, Trassir, Hikvision iVMS-4200, Dahua SmartPSS, UniFi Protect (appliance) | Blue Iris: 128-camera scale, built-in AI, hardware decode/encode, browser/phone apps, MQTT/ONVIF. Nx: discovery/PTZ, desktop/server/mobile split, reliability, API. Synology: appliance-grade simplicity and per-device workflow. Xeoma/SecuritySpy: macOS/Windows ease of setup. | Proprietary — study behavior/UX, do not copy assets/code; patents not a concern for concepts but avoid literal UI copying. |
| Enterprise VMS (reference only) | Milestone XProtect, Genetec Security Center, Avigilon Unity/Alta, Bosch BVMS, Honeywell, Verint, BriefCam | Evidence/playback UX, health monitoring, role separation; **do not pursue** multi-site failover, access-control convergence, enterprise integrations. | Proprietary. |
| Cloud/SaaS (reference only) | Verkada, Rhombus, Eagle Eye Networks, Arcules, Spot AI, Envoy (access), Ring/Nest/Arlo/Wyze | Onboarding wizard, zero-touch camera setup, mobile UX, alert clarity; **do not** build cloud service or paid tiers. | Proprietary; copy UX principles only. |

Research method per example: run their live demo or free tier if available;
record: time-to-first-camera, steps to record/playback/export, ONVIF camera
compatibility notes, CPU/RAM for 8/32 cameras, notification channels, auth
model, update path, license terms. Maintain a public comparison table in
`docs/comparisons/`.

## 3. Definition of "fully competitive" (exit criteria)

Target posture: the best free, local-first, privacy-compliant NVR with deeper
face recognition than Frigate, running on one Windows PC or Linux box at
64-128 camera scale, installable by a non-expert in under 15 minutes.

### 3.1 Feature parity checklist

P0 = required for the claim; P1 = strong parity; P2 = optional later.

| Capability | Needed level | Reference |
|---|---|---|
| Continuous + motion + event recording, 10 s segments, no re-encode when possible | P0 | Frigate/Blue Iris/Nx |
| Retention modes: continuous/motion/detection/alerts days, max disk GB, min free GB, emergency delete oldest | P0 | Frigate |
| Timeline playback (scrub, zoom, event/motion bands), multi-camera live, event clip pre/post-roll, export MP4 | P0 | all |
| ONVIF WS-Discovery + profile selection (main/sub), RTSP/HTTP/file/webcam sources, credentials in vault | P0 | Nx/Frigate/Blue Iris |
| Web UI (server-rendered/vanilla JS, no Node build required) with live, playback, events, people, settings, diagnostics | P0 | Frigate/Blue Iris UI3 |
| Auth: first-run admin, Argon2id/scrypt, sessions, CSRF, TLS or reverse proxy support; Admin/Operator/Viewer roles; audit log | P0 (RBAC) / P1 (2FA) | Nx/Synology/Blue Iris |
| Alerts: email SMTP, webhook (HMAC), MQTT + HA discovery, ntfy/Telegram; per-camera/person/role/zone rules; retries; delivery log | P0 | Frigate/Blue Iris |
| Hardware video decode/encode (NVDEC/NVENC, QSV/VAAPI, D3D11VA, VideoToolbox) with per-camera override and honest status | P0 | Frigate/Blue Iris |
| Object/person/vehicle detection (permissive-licensed ONNX model; person gate for faces), zones, line crossing/intrusion, loitering | P0 (objects) / P1 (rules) | Frigate/Blue Iris |
| Multi-face batched inference, detection/embedding provider selection, worker pool, CPU/GPU/OpenVINO/DirectML/CoreML | P0 | Frigate |
| Live restream for browsers/phones: WebRTC/MSE/HLS/MJPEG with H.264 compatibility fallback | P0 | Frigate/go2rtc |
| MQTT/HA integration, HTTP API with tokens, Prometheus metrics, webhooks | P1 | Frigate/Nx |
| Mobile-friendly PWA; native apps not required | P1 | Blue Iris/Nx |
| PTZ controls/autotracking (ONVIF), two-way audio | P1 / P2 | Nx/Blue Iris/Frigate |
| Semantic search (local CLIP-style ONNX) | P2 | Frigate |
| LPR, audio recording (off by default, legal warning) | P2 | Frigate/Blue Iris |
| Face recognition depth: calibrated thresholds, per-person overrides, unknown clustering UI, review queue, liveness/spoof rejection, export redaction | P0 (calibration/review) / P1 (liveness, redaction) | Vigil unique |
| Privacy/compliance tools: face recognition opt-in notice, retention presets, person delete/export, blur export, audit log, DPIA/privacy-notice templates | P0 | none have all |
| Multi-platform installers, Docker images, service management, `vigil doctor`, model manager, backups/migrations | P0 | Frigate/Blue Iris |

### 3.2 Measured scale and performance targets (to validate with harness)

These are engineering targets, not current measurements. Current measured:
12-14 streams at 5 analysis FPS, one face each, RTX 3050 (see
docs/insightface.md); display p95 47 ms.

| Tier | Cameras | Load | Target hardware | Acceptance |
|---|---|---|---|---|
| T1 | 8 | 4MP H.264 15 fps continuous record + 5 fps sub analysis with face recognition | Windows mini-PC with Intel iGPU/OpenVINO or RTX 3050 | 0 dropped analysis frames over 1 h; display p95 < 50 ms; RAM < 3 GB |
| T2 | 32 | Same, 8-16 cameras face-analyzed, 5 fps | 1 GPU (RTX 3050+) or Intel Arc/iGPU | 0 write errors; recording continuity >= 99.9%; CPU < 40% if hwdecode; RAM < 5 GB |
| T3 | 64 | Record all (stream copy), analyze 16, face on 8-12 | robust PC, SSD/NVMe or 1 Gbit+ link | 24 h soak: no segment gaps > 1 s other than camera outage; DB growth bounded; no memory growth > 5%/24 h |
| T4 | 128 | Record all (stream copy), analyze 16-24, no face or faces on 8 | server-class Windows/Linux | 24 h soak passes; UI responsive with 16 live tiles; documented sizing |
| Storage sizing | - | 2-4 Mbps/camera H.264 | disk calculator in UI/docs | 1 camera 2 Mbps 30 days = 648 GB; 4 cameras = 2,592 GB (see hardware-sizing.md) |

No multi-site/HA/failover claims; backup/restore and crash recovery are in
scope, cluster failover is not.

## 4. Target architecture (evolution, not rewrite)

```
Browser/PWA  Qt desktop (optional)  CLI        <- clients
        |             |                 |
        v             v                 v
   Local API/Web server (auth, REST, WebSocket events, MJPEG/HLS/WebRTC proxy)
        |                        |
        | static/session         +--> optional go2rtc sidecar (loopback, MIT) for WebRTC/MSE/RTSP restream
        v
  AppContext (single source of truth; existing)
   |- CameraManager: sources = ONVIF/RTSP/file (config) -> IngestWorker per camera
   |      IngestWorker: PyAV/FFmpeg demux+segment writer (stream copy, 10 s)
   |                    -> LatestFrame (display)
   |                    -> MotionQueue (sampled)
   |                    -> AnalyzeQueue (sub-stream, sampled, bounded/drop-oldest)
   |                    -> optional audio track (off by default)
   |- StorageManager thread: segment index validation, retention/quotas, orphan sync, cache->disk move
   |- Motion workers (existing)
   |- Inference pool (1..N workers, existing InferenceWorker logic): person/object detector -> face detect/embed (batched) -> tracker -> gallery -> Unknown grouper
   |- DBWriterThread (existing, batched): events, tracklets, clusters, notifications, recording_segment, audit, users
   |- Notifier pool (existing thread + channel adapters: SMTP/webhook/MQTT/ntfy/Telegram) with retry/cooldown
   |- Web/API server thread: FastAPI/ASGI + server-rendered UI (stdlib/Jinja) on its own event loop; DB reads via Reader
   |- Backup/migration runner (Alembic already in dev deps; promote to runtime for migrations)
```

Key rules:

- Display path unchanged: `LatestFrame` cap 1, display never touches queues.
- Recording path is independent of analysis and display: a slow disk must not
  block capture; writes go through a bounded recording queue with explicit
  "disk too slow" counter and emergency deletion, never a blocking write in
  the capture thread beyond native segment I/O.
- All model calls stay in inference workers. API/web threads only read
  snapshots, DB, and video segments.
- Every new subsystem has capability/status reporting: recording, storage,
  ONVIF, each provider, each notification channel; failures degrade visibly.
- SQLite remains the index (schema v5/v6 with Alembic migrations). Recordings
  live on disk with DB index; DB is rebuildable for segment index via sync.

## 5. Workstreams

Estimates are person-weeks for one experienced Python/systems developer;
parallelizable across 2-3 contributors. Include tests/docs in each.

### WS1 - Foundations, dependencies, Python/platform policy (3-4 pw)

Tasks:
- Move supported Python to 3.12-3.14 (3.9 EOL Oct 2025, 3.10 EOL Oct 2026;
  PyAV 19.1 needs >=3.12, ORT 1.32 >=3.11, PySide6 6.12 >=3.10,<3.16).
  Update CI matrix (3.12/3.13/3.14 on Windows/Linux; arm64 Linux), README,
  packaging. Keep a clear "last version supporting 3.9" note.
- Replace `shape_predictor_68_face_landmarks.dat` with
  `shape_predictor_5_face_landmarks.dat` in `analysis/backend.py`,
  `scripts/fetch_models.py`, docs and tests; keep backwards compatibility if
  a user already has the 68-point file (accept either, prefer 5-point).
  Update `docs/models.md`, `docs/calibration.md`, README; re-run recognition
  evaluation on ChokePoint/local sets and publish difference (expect near
  identical 128-d embeddings; dlib `get_face_chip` uses 5 points natively).
- Pin dependencies with constraints/uv lock; define extras:
  `[server]` (FastAPI/uvicorn/Jinja etc.), `[record]` (PyAV on >=3.12),
  `[gui]` (PySide6), `[dlib]`, `[insightface]` (allow 0.7.3-2.x range with
  compatibility tests, default stays minimal), `[dev]`. Test min/max versions
  (NumPy 1.26 vs 2.x, OpenCV 4.9 vs 5.x, PySide6 6.7 vs 6.12, ORT 1.16 vs
  1.32, PyAV 12 vs 19) in a matrix job; document the supported range.
- Add `pip-audit`/OSV scan, `pip-licenses`/reuse SBOM check, CycloneDX SBOM,
  license text bundle in every installer; automate in CI.
- Make FFmpeg an optional runtime: prefer PyAV wheels only after license
  audit; provide system-FFmpeg fallback path. Never ship GPL FFmpeg/libx264.
- Remove mandatory InsightFace package dependency if feasible: spike a
  minimal in-tree SCRFD+ArcFace ONNX loader (reuse existing alignment code)
  so only `onnxruntime` + model files are required; keep `insightface` package
  as optional compatibility path. Acceptance: same detection/embedding
  numbers on held-out validation, fewer transitive deps and no scipy/skimage.

Acceptance: CI green on all supported Python/OS combos; license bundle and
SBOM generated; `docs/dependencies.md` and `docs/platforms.md` exist.

### WS2 - Recording, storage, playback (12-16 pw)

Tasks:
- `video/recording.py`: segment writer per camera using PyAV (or FFmpeg
  subprocess fallback), stream copy for H.264/H.265, 10 s fMP4/MP4 segments
  written to cache then moved atomically to `recordings/<cam>/<date>/<hour>/<mm>.mp4`;
  parse timestamps; optional AAC audio; safe rotation on reconnect/stall;
  handle B-frames/keyframe alignment; corruption quarantine.
- `storage/recordings.py`: `recording_segment` table (camera_id, path,
  start_ts, end_ts, duration, size, codec, width, height, has_audio,
  has_motion, has_event, state); `StorageManager` thread: retention modes
  (continuous/motion/detection/alert days), `max_size_gb`, `min_free_gb`,
  emergency oldest deletion (free-space based like Frigate), hourly cleanup,
  orphan reconciliation (`vigil media sync`), disk stats, cache-full handling,
  backpressure counters.
- Recording modes per camera/global/schedule: off, continuous, motion,
  detection/alerts; optional pre/post capture for event clips; lock/export
  clips beyond retention.
- Clip service: build event clips from segments + preroll (stream copy when
  possible; re-encode fallback via OpenH264/hardware or user FFmpeg with clear
  status), export with range/format selection, optional face/person blur
  (later with redaction), timezone-correct display vs UTC storage.
- API/UI: timeline page (canvas/canvas-free vanilla JS) showing recording
  coverage, motion, events; segment HTTP range streaming; playback controls;
  download/export; multi-camera grid sync (P1); keyboard shortcuts; basic
  error states when codec unsupported by browser (suggest export/MJPEG).
- Tests: synthetic RTSP via MediaMTX/FFmpeg in e2e harness; segment duration
  and continuity; kill -9 recovery; disk-full; retention deletion; DB migration
  from schema v4; recording doesn't alter display latency test; 24 h soak script.
- Demo/benchmark tooling: `tools/scale_benchmark.py`/`tools/soak_test.py` generating N streams
  with configurable codec/bitrate; `tools/soak_test.py` producing a report.

Acceptance: T1/T2 scale passes; recording survives process kill and camera
reconnect; playback UI plays H.264 in Chromium/Firefox/Safari; retention and
free-space policies tested; no regression in latency or inference queues.

### WS3 - Local web UI, API, auth, RBAC (10-14 pw)

Tasks:
- `web/app.py`: ASGI app (FastAPI or Starlette) + uvicorn; static assets and
  server-rendered pages (Jinja2) + progressive JS; no Node toolchain required
  for installation/build. Bind `127.0.0.1:8080` by default; explicit
  `api.listen`; optional TLS cert/key; reverse-proxy headers documented.
- Auth: first-run setup token/admin creation; Argon2id (argon2-cffi) or
  scrypt; signed HttpOnly SameSite cookies; CSRF tokens; login rate limit and
  lockout; optional TOTP (pyotp) P1; API keys hashed with scopes; session
  invalidation on password change.
- RBAC: admin/operator/viewer; permissions for live, playback, export,
  settings, people/faces, audit, API; enforce in service layer, not just UI.
- Audit log table: login, config change, person/face changes, export, delete,
  user/role changes; read-only viewer page; CSV export.
- Pages: Live grid + single view (MJPEG preview fallback, WebRTC/MSE via
  optional go2rtc; low-res preview option), Playback/timeline, Events + clip
  viewer, People/faces + unknown cluster review/promote, Cameras + ONVIF
  wizard, Settings (edit TOML with validation/preview/apply; file upload for
  models; hardware matrix), Notifications, Diagnostics (`vigil doctor` data),
  Users/audit, Backup/restore. Mobile-responsive layout per DESIGN.md palette
  but web-specific CSS variables.
- Event stream: WebSocket or SSE for live event badge, overlay updates optional;
  keep separate from capture path; API response shapes stable and documented
  in OpenAPI.
- Security: headers (CSP, X-Content-Type-Options, frame-ancestors), no path
  traversal in media serving, range parser safety, validate webhook URLs and
  avoid SSRF to metadata endpoints, CSRF on all mutations, session fixation
  prevention, dependency audit. Add `SECURITY.md` threat model update.
- Optional go2rtc integration: auto-provision config from camera sources,
  loopback-only, random API port/token or firewall note, start/stop lifecycle;
  never expose port 1984/8554/8555 unauthenticated by default. MJPEG/segment
  fallback if absent.

Acceptance: a non-expert can install, open browser, create admin, add camera,
record, play back and export without editing TOML or using Qt; OWASP top-10
smoke tests pass; RBAC tests cover every endpoint; headless Linux remains
Qt-free.

### WS4 - Camera discovery, ONVIF, PTZ, stream management (5-8 pw)

Tasks:
- Pluggable streams per camera: `source` shorthand or explicit
  `streams.main/sub/third`; `record_stream`, `detect_stream`, `live_stream`;
  `{stream}` substitution kept; validation on load.
- ONVIF: WS-Discovery (UDP multicast, configurable interface), Device/Media
  service calls (GetDeviceInformation, GetProfiles, GetStreamUri), Digest auth,
  profile selection wizard; credential storage through existing vault; timeout
  and error surfacing. Spike library choice first (license, maintenance);
  fallback to direct RTSP URLs always available.
- ONVIF events (P1: motion/tamper if camera supports PullPoint/Subscription)
  and PTZ (continuous/relative/absolute move, presets, zoom) + simple
  autotracking P2; disable firmware-changing operations.
- RTSP transport option (`tcp` default, `udp` optional); reconnect/backoff
  already exists; ensure capture supervisor reports stream info (codec,
  resolution, fps) from the tap.
- Restream path: optional go2rtc sidecar managed by Vigil, or direct PyAV
  remux to MP4/MJPEG for the web UI; document codec/browser matrix. Never
  transcode all cameras by default (CPU cost). Per-camera transcode only for
  live viewers needing H.264.
- Interoperability test matrix: record sample streams from FFmpeg/MediaMTX
  for H.264/H.265, MJPEG, audio/no audio; manual community camera report
  template. Test ONVIF with at least 2 physical/virtual devices (spike) and
  document untested profiles.

Acceptance: discovery finds test ONVIF device, profile sub/main selected,
PTZ commands tested on one camera, malformed/locked camera never crashes app.

### WS5 - Notifications and integrations (4-6 pw)

Tasks:
- Channel interface + retry/backoff/rate limit; delivery log visible in UI and
  DB (`notification` table already exists; extend with retries/error).
- Channels: SMTP (TLS/STARTTLS, optional OAuth2 later), generic webhook with
  HMAC signature + retries, MQTT publish + Home Assistant discovery topics,
  ntfy, Telegram bot; keep desktop toast. Per-event rules: camera, type
  (known/stranger/uncertain/motion/person/object/offline/online), person,
  role, watchlist, zone, schedule/quiet hours; attach snapshot or clip link.
- Instance info in messages: camera name, person name, timestamp local+UTC,
  score, event ID/deep link to web UI.
- Public automation API: token-auth REST endpoints to list events, query
  snapshots/clips, subscribe via MQTT; document Home Assistant examples.
- Privacy: notifications include thumbnails only if enabled; no face
  embeddings/threshold internals in payloads.

Acceptance: all channels have integration tests with local mock servers;
delivery statuses accurate; no event lost on channel failure; network
activity only when channel enabled.

### WS6 - Object/person detection and analytics (8-12 pw)

Tasks:
- License audit + model manager entries for object detector (shortlist
  permissive: SSD MobileNet COCO, YOLOX, RT-DETR/D-FINE, OpenCV Zoo; verify
  each model and training data license; record in `docs/models.md` with
  hash pinning and license notice; fetch script requires acceptance).
- `analysis/objects.py`: ONNX detector wrapper with same provider contract as
  face backends; mapping labels to EventType (`person`, `vehicle`, `animal`,
  `package`?); confidence/NMS/IoU tracker reuse/generalize; zone logic
  (existing motion zones extend to normalized polygon + line/zone rules).
- Person gate for face recognition: detect person first, crop/track, then
  face detection inside person boxes (Frigate-style). Config flag
  `face.require_person_gate`; fallback to full-frame face detection if object
  detector disabled/missing.
- Rules engine: zone enter/leave/loiter, line crossing (P1), object count/
  threshold, per-rule severity; store alerts vs detections like Frigate's
  review model (alerts need higher confidence or rule hit). Configurable per
  camera/zone/schedule.
- Integration with motion: object detection only on motion/sampled frames;
  bounded queues per analysis worker; batched frames where possible (one
  object detection per frame, N faces batched per frame).
- UI: overlay boxes with object labels (reuse OverlayStore), events filter by
  type/label, zones editor with canvas free / simple normalized coordinate
  preview.

Acceptance: person detection gates faces without losing known faces on
held-out set; 8 cameras 4MP sub-stream 5 fps on RTX 3050/Intel Arc; missing
model cleanly disables objects, faces/motion still work; license notice shown
in model manager and Diagnostics.

### WS7 - Face recognition upgrades (5-8 pw)

Tasks:
- Batch multi-face embedding in one ONNX call; avoid per-face Python overhead;
  reuse detection cache; track best observation; keep existing decision math
  and calibration tests.
- Liveness/anti-spoofing (P1): evaluate InsightFace 2.x liveness addon license
  and standalone open models; default off until configured; report liveness
  score/reason; never hard-enroll spoofed photos in review queue. Must not
  claim perfect spoof rejection.
- Unknown visitor management UI: list clusters with best crops, first/last
  seen, visit counts, merge/split, promote to known person with chosen photos,
  delete cluster and its events (privacy), dismiss. Feedback into gallery.
- Gallery UX: multi-photo upload, quality feedback, cross-camera enrollment
  notes, per-person thresholds with recalibration button (existing
  leave-one-out tools surfaced), calibration report download; per-camera
  threshold overrides.
- Optional liveness/detector provider split and per-camera face enable.
- Keep calibration/benchmark scripts green; add CI subset; publish updated
  held-out validation with 5-point dlib and new features.

Acceptance: batch path yields measurable throughput gain (benchmark before/
after); review queue/promote flow tested end-to-end; privacy deletion removes
photos, embeddings, snapshots (optional) and cluster records.

### WS8 - Configuration flexibility (6-8 pw)

Tasks:
- Schema v2 (still TOML, backward compatible):
  - Per-camera overrides for *any* section (`[cameras.record]`,
    `[cameras.face]`, `[cameras.inference]`, `[cameras.notify]`,
    `[cameras.detection]`, `[cameras.hardware]`) resolved global < profile <
    camera < schedule.
  - New sections: `api`, `auth`, `record`, `hardware`, `detection`, `rules`,
    `logging`/`metrics`, `backup`, `notifications` channels (replacing simple
    `notify` while remaining compatible).
  - `profiles` named bundles + `schedules` day/night/weekday; assign per
    camera/rule.
  - `include = ["cameras/*.toml"]` or config dir; environment overrides
    `VIGIL__SECTION__KEY=...` for containers; secrets always via vault refs,
    never inline in env docs.
  - Streams: `[[cameras.streams]] name="main"/"sub"`, URL or ONVIF profile.
- CLI: `vigil config get/set/unset/validate/diff/migrate`, `vigil config
  export/import`; schema version stored in TOML and DB; automatic migration
  with backup; unknown keys remain errors with actionable messages.
- Web settings editor: form + raw TOML validation + diff + apply (live
  reload where supported, restart required flags), rollback; Import/export.
- Model manager: `vigil models list/install/verify/remove/fetch --accept-license`
  for dlib/InsightFace/object models; offline directory install; status.
- Presets: "motion only (no models)", "privacy default (no face)", "home NVR",
  "small office NVR", "camera test bench (synthetic videos)".

Acceptance: every new field has live apply or explicit next-launch note and is
covered by the settings-audit test; a config from 2.3 loads unchanged; per-camera
overrides verified for each section.

### WS9 - Legal, privacy and license compliance (3-5 pw + ongoing)

Tasks (product features and docs):

License engineering:
- Create `THIRD_PARTY_LICENSES.md` + bundled license texts; add CI check that
  every distributed wheel/model notice is present; SBOM release artifact.
- Qt/PySide6 LGPLv3 compliance: keep dynamic linking; no merged/static Qt;
  allow users to replace Qt DLLs in the bundle (document); about/help shows
  Qt + LGPL notice + source link; include LGPLv3 text. Do not use Qt modules
  that change obligations without review.
- FFmpeg/PyAV: identify wheel build (LGPL vs GPL); prefer LGPL-only; include
  FFmpeg notice + exact source link/offer per ffmpeg.org checklist; never
  bundle libx264/GPL builds; if using system FFmpeg, document user-installed
  dependency and don't redistribute. Note H.264/H.265 patent uncertainty in
  docs without claiming legal clearance.
- Models: never bundle third-party weights in the repo/release; downloader
  shows license + hash pinning + explicit acceptance. InsightFace packs stay
  non-commercial research (project is non-commercial; do not solicit payments
  tied to the project without legal review). dlib models: switch to 5-point
  landmark model; record public-domain/CC0 status. Object detector and
  liveness model license audit before inclusion (AGPL/GPL detectors are not
  acceptable to bundle or default-download without clear terms).
- NVIDIA CUDA/cuDNN: stop bundling redistributed DLLs by default until terms
  confirmed; detect system runtime and offer a separate user-initiated
  provider pack with license display and hash if allowed.
- Add "About / Licenses" page showing Vigil MIT, dependencies, models and
  source links; CLI `vigil licenses [--json]`.

Operator compliance features:
- Face recognition **off by default for new installs** (first-run wizard asks
  and shows notice that face recognition processes biometric data; enabling
  requires explicit confirmation). Existing configs keep behavior.
- Legal notice templates in `docs/compliance/`: camera signage examples,
  privacy notice snippets, DPIA starter questions, records of processing
  (RoPA) starter, retention policy guidance, data subject request runbook,
  incident response. Explicit "not legal advice; consult counsel" header.
- Data subject tooling: `vigil people export ID --json` and `delete ID`
  (photos, embeddings, cluster links; option to keep/delete events/snapshots
  with documented semantics), `vigil events delete --camera --person --before`
  with confirmation and audit record; web UI equivalents gated by role.
- Retention/privacy presets: max retention caps, snapshot off option, embed
  encryption at rest option (use existing cryptography/Fernet/DPAPI; key
  handling documented), optional blur export.
- Audit log + access controls (WS3) as compliance evidence; no telemetry,
  no outbound calls except configured notification channels/model downloads;
  Diagnostics shows network endpoints configured.
- Legal docs: GDPR/EU AI Act (reference current consolidated text; avoid
  prohibited uses: emotion recognition in workplace/education, biometric
  categorisation by sensitive attributes, untargeted scraping, real-time
  remote biometric identification in publicly accessible spaces for law
  enforcement; deployer duties/transparency and FRIA applicability depend on
  jurisdiction/use; check 27/07/2026 consolidation), US state biometric laws
  (Illinois BIPA, Texas CUBI, Washington; California CPRA sensitive PI),
  audio recording consent laws (audio off default), UK ICO, Canada, Australia,
  Brazil; add a jurisdiction checklist in docs. Recommend legal review before
  publishing as advice.

Acceptance: release artifact includes complete license bundle/SBOM; `vigil
licenses --json` matches; no GPL-incompatible binary or non-commercial model
redistributed; first-run face opt-in implemented; compliance docs reviewed
for "not legal advice" and current AI Act reference; DSR flow tested.

### WS10 - Packaging, installers, platform setup (6-8 pw)

Targets:
- Windows 10/11 x64: signed installer if a free OSS signing route is available
  (e.g. SignPath Foundation eligibility to verify), otherwise unsigned with
  clear SmartScreen note; portable zip; "Lite" bundle without CUDA DLLs (small)
  + optional GPU provider pack; optional Windows service (`vigil service
  install`) and tray/desktop app; existing PyInstaller spec updated.
- Linux: Docker/Compose images (amd64, arm64; standard CPU, OpenVINO, NVIDIA
  runtime variants similar to Frigate, documented; non-root container, volumes
  `/config`, `/data`, `/media`, healthcheck); `.deb`/`.rpm` via nfpm (verify
  license, MIT); rootless/systemd install script updated; apt prerequisites
  optional; no mandatory dlib build.
- macOS 12+/13+: experimental/community support: pip/venv install script,
  launchd service, CoreML provider, VideoToolbox decode, Apple Silicon
  primary; do not promise full parity until CI runner + hardware test exists.
- ARM64 Linux: Docker image and core tests; document CPU performance and
  optional accelerators (OpenVINO NPU/GPU; Hailo/RKNN later).
- Docker/HA: optional Home Assistant add-on (Frigate-style) later; at minimum
  MQTT discovery works with existing HA.
- First-run wizard `vigil setup` (CLI + web) covers: admin account, storage
  path/quota, hardware/model scan, model downloads (license acceptance),
  camera discovery/URL test, face opt-in notice, service install, sample
  camera/video test.
- `vigil doctor --json` extended: providers actually initialized, decode
  hwaccel, disk/free space, ports, models with licenses, DB schema, open
  recordings, config warnings.
- Updates: opt-in update check only; no background phone-home; Docker tags
  pinned; migrations automatic with backup and clear rollback.

Acceptance: clean VM tests: Windows install -> running service + web UI in
<15 min; Ubuntu 24.04 -> working via Docker in <10 min and via installer in
<15 min; uninstall preserves user data with documented path; no Qt required
on headless; bundle sizes documented and CUDA libs not duplicated.

### WS11 - Scale and hardware validation (4-6 pw, overlaps WS2/6)

Tasks:
- `tools/scale_benchmark.py`: generate N synthetic RTSP streams via
  MediaMTX/FFmpeg (H.264/H.265, 1080p/4MP, 15 fps) with clock overlays; run
  recording only, recording+analysis, full; report CPU, RAM, GPU, VRAM,
  decode mode, dropped frames, segment gaps, disk MB/s, inferred queue
  behavior, display latency.
- Provider smoke matrix script: CUDA, CPU, OpenVINO CPU/GPU/NPU, DirectML
  Windows, CoreML, ROCm (note ORT docs mark ROCm deprecated — verify), XNNPACK;
  run tiny inference and report actual provider and fallback.
- Soak tests 24 h in CI nightly (self-hosted/community machines if no hosted
  GPU). Publish results in `docs/benchmarks.md` per release with hardware
  specs and exact commands.
- Tune: thread counts, OpenCV/ORT thread limits, decode offload, inference
  worker pool sizing per device, recording buffer sizes, SQLite batch sizes,
  PyAV threading; add instrumentation metrics.
- Camera sizing calculator in docs/UI (bitrate x cameras x retention).

Acceptance: T1/T2 hit targets on documented reference hardware; T3/T4 soak
passed or documented gap list; provider matrix published honestly
(tested/experimental/unsupported); no false claims.

### WS12 - Testing, docs, community (continuous, 1-2 pw per phase)

- Extend tests: config migration/settings audit, recording integrity,
  playback API, ONVIF parsers with recorded SOAP fixtures, auth/RBAC, license
  bundle check, provider fallbacks, object detection, notifications mocks,
  redaction/DSR deletion.
- Keep display-latency and inference-invariant tests mandatory in every PR;
  add recording/web-path non-interference test.
- Docs: update README positioning, comparisons, quickstarts per platform,
  hardware sizing, camera compatibility reports, compliance docs; add
  CONTRIBUTING "how to add a model/provider/channel" guides.
- Community: issue templates, discussion category "camera reports",
  benchmark submissions; semver release notes; deprecation policy; no
  commercial support promises. Do not add paid support/donations that could
  conflict with non-commercial model terms without legal review.

## 6. Dependency and hardware compatibility policy

| Dimension | Policy |
|---|---|
| Python | Support 3.12, 3.13, 3.14 (3.12 is CI minimum). Drop 3.9/3.10 with release note. Test 3.15 before endorsing once wheels exist. |
| Dependency pinning | Committed lock/constraints per minor release; extras for optional subsystems; CI lower-bound and upper-bound matrix for numpy/OpenCV/PySide6/ORT/PyAV/insightface; no unbounded upper limits for core libs without test. |
| Fail behavior | Every optional dependency/model/provider absence degrades with explicit status in `doctor`, logs, UI; never crash the process; never silently claim a provider/model. |
| OS matrix | Windows 10/11 x64 (primary desktop/server); Linux Ubuntu 22.04/24.04/26.04, Debian 12/13 x86_64+arm64 (Docker + installer); macOS 13+ Apple Silicon experimental (CoreML/VideoToolbox) once CI runner exists; Intel macOS best-effort. |
| GPU inference | CPU (baseline), NVIDIA CUDA (primary GPU), Intel OpenVINO (CPU/iGPU/Arc/NPU), Windows DirectML/Windows ML (verify ORT status), Apple CoreML, AMD ROCm (verify ORT deprecation). Independent provider setting for detection vs embedding; auto with truthful fallback. |
| Video decode | Auto-detect: NVDEC, Intel QSV/VAAPI, AMD VAAPI, D3D11VA (Windows), VideoToolbox (macOS); per-camera override; fallback to software decode; report actual decoder in UI/doctor; optional recording stream copy bypasses decode. |
| Hardware sizing | Publish matrix for CPU-only, Intel iGPU/Arc, RTX 3050 8 GB reference, higher GPUs, ARM64; include camera counts at 5 fps face analysis and object detection separately (confirmed by benchmarks). |
| Models | Model manager with pinned SHA256 + license notice + acceptance; repo/release contains no third-party weights. License-clean candidates evaluated per model; non-commercial packs opt-in only. |
| Binary distribution | No GPL-only components (no x264 GPL builds); LGPL notices/source offers for Qt/FFmpeg; no bundled proprietary GPU runtime until terms verified; signed/checksummed releases; SBOM. |

## 7. Configuration examples (target shape)

Backwards compatible with 2.3 TOML; new schema version field with migration.

```toml
schema = 2

[api]
enabled = true
listen = "127.0.0.1:8080"
tls_cert = ""
tls_key = ""

[auth]
enabled = true

[record]
enabled = true
dir = ""                 # default <data_dir>/recordings
segment_s = 10
codec = "copy"           # copy | h264 (re-encode fallback)
audio = false
continuous_days = 3
motion_days = 14
event_days = 30
max_size_gb = 0          # 0 = unlimited
min_free_gb = 10
pre_capture_s = 5
post_capture_s = 10
cache_dir = ""           # default <data_dir>/cache/segments

[hardware]
decode = "auto"          # auto|none|nvdec|qsv|vaapi|d3d11va|videotoolbox
[hardware.face]
detect_provider = "auto"
embed_provider = "auto"
[hardware.objects]
provider = "auto"

[detection]
enabled = true
model = "nanodet_plus_m_1_5x_416"   # audited Apache-2.0 OpenCV Zoo default (3.1)
objects = ["person", "car", "truck", "bicycle"]
person_gate_faces = true
min_score = 0.5

[face]
detector = "none"        # new installs start without biometric processing

[profiles.night]
record.continuous_days = 0
motion_days = 7
face.detector = "none"

[schedule.office]
days = "mon-fri"
start = "08:00"
end = "18:00"
profile = "office"

[[cameras]]
id = "gate"
name = "Gate"
source = "onvif://user:pass@192.168.1.50"   # or "vault" / rtsp URL
record_stream = "main"
detect_stream = "sub"
live_stream = "sub"
profile = "day"

[cameras.record]
continuous_days = 1
event_days = 60

[cameras.face]
detector = "insightface"

[[cameras.zones]]
name = "walkway"
points = [[0.30, 0.35], [0.80, 0.35], [0.85, 0.90], [0.25, 0.90]]
threshold_pct = 2.0

[[rules]]
name = "gate after hours"
camera = "gate"
profile = "night"
when = ["person", "stranger"]
zone = "walkway"
actions = ["notify:webhook", "record:alert"]
```

## 8. Delivery sequence and effort

| Phase | Scope | Est. effort (1 dev) | Exit criteria |
|---|---|---:|---|
| 0. Compliance & modernization (v2.5) | WS1, WS9 license basics, WS8 schema prep, CI matrices | 5-7 pw | 3.12-3.14 supported, 5-point model, license bundle+SBOM, deps pinned, docs/platform matrix, no GPL/non-commercial redistribution |
| 1. NVR core (v3.0) | WS2 recording/storage/playback, WS3 web/API/auth minimal, WS4 basic ONVIF/RTSP, WS8 config v2 | 22-30 pw | Record/play/export via browser on Windows/Linux, ONVIF add-camera wizard, T1/T2 pass; 64-cam record-only test |
| 2. Alert & manage (v3.1) | WS3 remainder (RBAC/audit/UI polish), WS5 notifications/integrations, WS4 PTZ/restream, WS10 packaging Docker/installers | 16-22 pw | Email/webhook/MQTT/ntfy, Docker amd64/arm64, Windows service, RBAC/audit, T3 soak pass, privacy/DSR flows, compliance docs |
| 3. Intelligence & hardware breadth (v3.2) | WS6 object detection/rules, WS7 face upgrades, WS11 scale/hardware matrix | 16-24 pw | Person gate + object events, provider matrix, batched face inference, T3/T4, benchmark report |
| 4. Parity polish (v4.0) | WS10 macOS/HA add-on (optional), WS6 P1 rules, signal/audio/LPR optional, semantic search spike, WS12 docs | 10-16 pw | Parity checklist P0 complete; P1 scope agreed; public release |
| Total | | ~70-100 pw solo (≈12-18 months) or 5-8 months with 2-3 active contributors |

First 30/60/90 days:

- Days 1-15: license audit + SBOM baseline; switch to 5-point model; Python
  3.12 floor; pick recording stack (PyAV vs system FFmpeg) after license/wheel
  spike; define `recording_segment` schema and segment layout.
- Days 16-30: segment writer + storage manager + tests on synthetic streams;
  config v2 per-camera override groundwork; latency-invariant test extended.
- Days 31-60: minimal FastAPI web UI (live MJPEG, events, playback timeline);
  auth; ONVIF discovery spike; notification adapters (webhook/MQTT first).
- Days 61-90: recording/playback/export end-to-end in browser; retention and
  disk quotas; Docker image; T1/T2 benchmark; publish v3.0-alpha with known
  gaps documented.

## 9. Verification and QA harness

- Synthetic camera farm: MediaMTX/FFmpeg RTSP streams with burned clocks,
  H.264/H.265, 1080p/4MP, audio/no audio, stalls/disconnects.
- Unit/integration: recording segmentation, crash recovery, retention,
  quota, playback range serving, config migration, auth/RBAC/CSRF, ONVIF SOAP
  fixtures, license manifest, model downloader hashes, provider fallback.
- E2E: existing latency tests remain blocking; add web/record path latency
  check; browser smoke (Playwright optional dev-only dep) for login, live,
  playback, export, settings, people; if adding Playwright, keep it dev-only
  (Apache-2.0) and not runtime.
- Soak/perf: nightly or release-run scripts; publish `docs/benchmarks.md`
  with hardware, OS, dependency versions, exact commands, raw JSON.
- Platform CI: Windows 3.12-3.14 GUI+core; Linux containers Ubuntu 22.04/
  24.04/26.04, Debian 12/13 x64 and arm64; Docker build smoke; macOS runner
  once available; optional GPU runner for provider tests (else labelled
  manual/community verified).
- Security: dependency audit, secret scan, THIRD_PARTY notices check, image
  scan for Docker, `pip-audit`, fuzz config/API inputs (Hypothesis optional).
- Release checklist: version bump, changelog, migrations tested from previous
  release DB, upgrade backup, installers signed/checksummed, license bundle,
  SBOM, benchmark table, docs updated.

## 10. Risks and mitigations

| Risk | Mitigation |
|---|---|
| Scope creep beyond non-profit capacity | Phase gates; phase 1 strictly recording/web/ONVIF; non-goals list enforced; no cloud/enterprise features. |
| Recording stack licensing/patent issues | Stream copy first, no GPL FFmpeg/x264, license audit of PyAV wheels, user-installed FFmpeg fallback, legal caveat in docs. |
| Model license violations (detectors/liveness) | Model allowlist with audited licenses, never bundle weights, explicit acceptance UI, CI manifest check. |
| InsightFace non-commercial terms conflict | Project remains non-commercial, no paid support/donations tied to weights; keep opt-in; evaluate permissive model alternative; legal review before any funding. |
| Scale claims fail on real hardware | Benchmark-driven targets; publish honest matrices; T3/T4 as release gates only when tested; document hardware requirements. |
| Web UI adds security exposure | Loopback default, auth/CSRF/rate limits/headers, optional TLS/reverse proxy docs, threat model, security tests; go2rtc loopback-only. |
| Python ecosystem breakage (Python 3.12 floor, PyAV/ORT/Qt updates) | Lock + min/max CI matrix, extras isolation, compatibility shims, deprecation policy. |
| Disk/storage failures | Atomic segments, validation, quota/emergency pruning, DB rebuildable segment index, health alerts, backup/restore. |
| Maintainer burnout / single maintainer | Modular workstreams, docs, small PR reviewer checklist, avoid bespoke binaries; lean on MIT go2rtc/FFmpeg rather than writing media stack. |
| Compliance docs misread as legal advice | Mark "not legal advice", templates only, reference official sources/current consolidated AI Act, recommend counsel. |

## 11. Non-goals

- Cloud service, accounts, subscriptions, paid features, telemetry.
- Selling hardware or bundling NVIDIA/cuDNN proprietary runtimes without
  verified terms.
- Enterprise multi-site failover, access-control convergence, alarm
  receiving, operator walls, marketplace/partner programs.
- Prohibited AI uses: emotion recognition in workplace/education, biometric
  categorisation by sensitive attributes, social scoring, untargeted face
  scraping, real-time remote biometric identification in public spaces for
  law enforcement.
- Native iOS/Android apps in the first two phases (responsive PWA first).
- Proprietary camera-cloud integrations (Ring/Nest/Arlo cloud) as core; they
  stay out unless an open local path exists.

## 12. Things to verify before coding starts

1. Exact AI Act 27/07/2026 consolidated obligations/deadlines for deployers
   vs providers; have counsel review compliance docs.
2. PyAV 19.1 wheel FFmpeg configuration and license (LGPL-only? x264/x265 in
   wheel?) or choose system FFmpeg subprocess route.
3. NVIDIA CUDA/cuDNN redistribution terms; current packaging copies DLLs.
4. ONNX Runtime provider packaging for CUDA/OpenVINO/DirectML/CoreML in 1.32;
   CUDA/cuDNN version requirements; ROCm deprecation status.
5. Object detector and liveness model licenses (per model + dataset); build
   the allowlist.
6. ONVIF library choice (license, maintenance, digest auth, WS-Discovery)
   and test against real/virtual devices.
7. dlib 5-point model compatibility with current DlibBackend embedding path
   and resulting accuracy vs 68-point on ChokePoint/local sets.
8. Blue Iris/Nx pricing not needed for this plan; if used in docs, verify
   from official sources at publication time.
9. Free code-signing route eligibility for an OSS non-profit Windows build
   (e.g., SignPath Foundation terms).
10. InsightFace 2.x API/license differences and whether a minimal in-tree
    SCRFD/ArcFace ONNX loader passes the existing held-out validation.

## 13. Implementation checkpoint v3.0.0 (25 December 2026)

> **Updated remaining-work plan (25 December 2026, after v3.2.0):**
> [competitive-plan-remaining.md](competitive-plan-remaining.md) is the
> actionable v3.3–v3.6 backlog (default media stack, gated stream-copy recording,
> browser E2E, web UI/remote restream, Windows service, hardware decode, RTSP
> soak evidence, physical ONVIF, model validation, TOTP, docs closure).

> Sections 13.1-13.4 are the historical v3.0.0 checkpoint retained for audit
> trail. Their gap columns and "next steps" are superseded by section 13.5
> (v3.1.0 software completion) and 13.6 (final review re-validation); do not
> read 13.2-13.4 as the current product status.

### 13.1 Verification snapshot

- Full local test suite: **688 passed, 3 skipped** (POSIX-only file-mode tests
  on Windows); includes GUI offscreen tests and e2e latency tests.
- Hot-path benchmark remains within budget: gallery `min` ~0.72 ms/query,
  pipeline ~0.26 ms/frame, display tile frame reuse ~0.002 ms, no change to
  `LatestFrame`/drop-oldest queue invariants.
- License check passes: 17 components, 6 model notices; SBOM generator emits
  CycloneDX 1.5.
- Synthetic scale/soak smoke tooling runs locally; **no T1-T4 reference
  hardware or 24-hour soak has been run**, no Docker image was built in this
  environment, no Windows installer was rebuilt/signed, and no physical
  ONVIF/RTSP camera, GPU provider matrix, or audited object model was tested.
- Therefore: this is a **release milestone**, not verified full parity with
  Blue Iris/Nx Witness/Synology/Frigate across the market checklist.

### 13.2 Workstream status

| Workstream | Status | Verified in code/tests | Remaining gap |
|---|---|---|---|
| WS1 Foundations/dependencies/platform | Partial | Python 3.12-3.14 metadata/extras/constraints, 5-point dlib with legacy fallback, SBOM/license/CI matrix, Docker config | CI/Docker/installers not executed on all OS/Python combos here; `insightface` 2.x compatibility not tested; wheel FFmpeg license audit not completed |
| WS2 Recording/storage/playback | Partial | Independent recorders, FFmpeg/PyAV copy + OpenCV fallback, segments/retention/quota/free-space, orphan sync, range streaming, clip export/redaction, tests | Motion/event gating uses re-encode fallback; no exact pre/post-roll trimming UI, multi-camera sync scrub, 64-camera continuity/24h soak, kill -9/dangling FFmpeg recovery test |
| WS3 Web/API/auth/RBAC | Partial | Stdlib threaded server, setup/login, scrypt, sessions/CSRF/lockout, RBAC/API scopes, audit, pages/APIs, MJPEG, SSE, metrics, backups download | No TOTP/2FA; no backup restore endpoint/UI; no PWA manifest/service worker; playback/people/cameras UI basic; WebRTC/HLS/MSE absent |
| WS4 ONVIF/PTZ/streams | Partial | WS-Discovery parser, Digest SOAP client, profiles/stream URI, origin/redirect guards, basic PTZ, main/sub/third stream config, fixture tests | No real/virtual ONVIF device interoperability test; no ONVIF PullPoint events; no autotracking; PTZ UI not a full joystick/preset wizard |
| WS5 Notifications/integrations | Partial | SMTP TLS verified, webhook HMAC, ntfy, Telegram, lazy MQTT/HA discovery, retries/cooldowns/rules/quiet hours, delivery log + tests | MQTT requires optional paho and was not tested against a real broker/HA; no public HA example/automation API cookbook; no snapshot attachment upload to all channels |
| WS6 Object detection/rules | Partial | ONNX wrapper/NMS, person gate, zones/enter/leave/loiter/line/count, model registry/verify/license-gated fetch, pipeline events/overlays, tests | No audited permissive detector weights downloaded/benchmarked; no real accuracy/performance validation; person gate depends on user-supplied model; rules UI not a polygon editor |
| WS7 Face upgrades | Partial | Batched embedding path + equivalence test, liveness hook/rejection, cluster review/merge/split/promote/delete, DSR export/delete, embedding encryption | No liveness model bundled/validated; no dedicated uncertain-face review UI; no per-camera threshold UI/calibration report download; no spoof rejection accuracy claim |
| WS8 Config v2 | Partial | schema 2, includes, env overrides, profiles/schedules, per-camera overrides, rules, CLI get/set/unset/validate/diff/migrate/export/import, web raw TOML save | Qt Settings page still exposes legacy 8 sections (new sections via web/TOML); backup scheduler and some hardware decode/provider knobs are config/status only; every field live/next-launch audit not exhaustively tested |
| WS9 Legal/privacy/licensing | Partial | License bundle/SBOM/CLI, 5-point dlib, no bundled weights/NVIDIA DLLs by default, face opt-in setup, DSR/audit, compliance templates, embedding encryption | Legal texts/templates need counsel review; InsightFace non-commercial terms remain; CUDA redistribution/SignPath/object model licenses unverified; no blur-export browser UI control (API supports it) |
| WS10 Packaging/platforms | Partial | Dockerfile/compose (non-root/loopback/healthcheck), macOS experimental script, Windows scripts, systemd installer, CUDA opt-in, doctors/status | Docker build not run here; Windows bundle/installer not rebuilt/signed; macOS/CoreML/VideoToolbox untested; no `.deb`/`.rpm` or HA add-on; backup restore absent |
| WS11 Scale/hardware validation | Not verified | Synthetic `scale_benchmark.py`, `soak_test.py`, `provider_smoke.py`, sizing calculator/docs | T1-T4 acceptance runs, real RTSP camera farms, GPU/iGPU provider matrix, 24h soaks, memory/segment-gap certifications not performed |
| WS12 Tests/docs/community | Partial | 688 tests, docs for dependencies/platforms/benchmarks/sizing/compliance/comparisons, release notes | Community camera report issue template/benchmark submissions; updated screenshots/demo stack; published release benchmark JSON |

### 13.3 P0 parity exit criteria verdict

- Recording/retention/playback/export: **partial** (working core, missing exact
  clip trim UI, 24h continuity proof, and full timeline UX).
- ONVIF profile discovery/selection + credentials vault: **partial** (code and
  fixtures only; no real device verification).
- Web UI/API with auth/RBAC/audit: **implemented for core flows**, but mobile
  PWA and some management UI polish remain.
- Alerts channels/rules/log: **implemented and unit-tested with mocks**; real
  SMTP/MQTT/HA deployment not verified.
- Hardware decode/encode with per-camera override and honest status:
  **not implemented as real decode acceleration** (status/config only;
  stream-copy recording avoids decode).
- Permissive object detector + person gate + rules: **scaffolded**, no audited
  weights or real accuracy/perf verification.
- Batched face inference/provider selection: **batch path implemented**;
  provider matrix (OpenVINO/DirectML/CoreML/ROCm) unverified.
- Live restream for browsers/phones (WebRTC/MSE/HLS/MJPEG): **MJPEG only**;
  WebRTC/MSE/HLS/go2rtc integration is a remaining P0 gap.
- Face depth/privacy/DSR/compliance tooling: **largely implemented** with
  liveness-model and UI-review gaps.
- Multi-platform installers/Docker/service/model manager/backups/migrations:
  **partial** (Docker files present but unbuilt here; backup restore missing;
  Alembic not promoted to runtime migrations).
- T1-T4 scale targets: **not verified**.

### 13.4 Next steps before claiming full competitiveness (historical v3.0.0 list; superseded by 13.5/13.6)

1. Run CI/Docker/installer matrices on real Windows/Linux/arm64 runners and
   publish v3.0 benchmark JSON (including optional GPU provider matrix).
2. Implement/verify hardware-accelerated decode and WebRTC/MSE/HLS/go2rtc
   restream path; add mobile PWA manifest/service worker.
3. Audit and integrate a permissive object detector + optional liveness model;
   publish accuracy/latency measurements and license notices.
4. Add backup restore + runtime migration workflow; complete timeline UI
   (scrub/zoom/event bands/multi-camera sync) and exact pre/post-roll clip
   export; add photo/unknown review UI polish and Qt parity note/editor for
   config v2 sections.
5. Execute T1/T2/T3/T4 hardware runs and 24-hour soaks; resolve gaps before
   making 64-128 camera claims.

### 13.5 P0 completion update (25 December 2026, v3.1.0)

Implemented and test-covered after the v3.0.0 checkpoint:

- **Live restream:** optional loopback-only go2rtc sidecar (`[restream]`),
  generated private YAML config, lifecycle/status API, `/api/cameras/<id>/
  restream` and Live-page WebRTC/MSE link when active; MJPEG remains the
  universal fallback. Verified by starting/stopping the actual Windows go2rtc
  binary outside the repo and reaching its loopback `/api/streams`.
- **Hardware decode:** per-camera OpenCV `CAP_PROP_HW_ACCELERATION` passed as
  an open parameter (`auto/none/nvdec/qsv/vaapi/d3d11va/videotoolbox`) with
  honest actual-mode and fallback reason in capture stats/diagnostics;
  `ffmpeg -hwaccels` reported by `vigil doctor`/Diagnostics. Stream-copy
  recording still bypasses decode.
- **Object detection audit/integration:** added audited, hash-pinned
  `nanodet_plus_m_1_5x_416` (OpenCV Zoo Apache-2.0, NanoDet Apache-2.0, COCO
  dataset terms noted), NanoDet output decoder/input normalization, registry
  fetch/verify, model notice; default detection model changed to the audited
  NanoDet entry. Actual ONNX model loaded on `CUDAExecutionProvider` and
  decoded its 6-output export correctly: on an 810x1080 street image it found
  5 objects (person 0.775, bus 0.642, 3 persons 0.37–0.49) at 10.2 ms p50 /
  10.8 ms p95 per frame after warmup; blank frame 0 detections. Person gate
  and object events share the pipeline.
- **Backup/restore and migrations:** staged restore with integrity/table
  validation, automatic pre-restore safety backup created with the SQLite
  backup API (includes uncheckpointed WAL pages), applied explicitly during
  GUI/server startup before any database connection opens (CLI commands do not
  swap the live DB), CLI `vigil backup list/create/verify/restore`, web restore
  endpoint/UI; automatic private pre-migration backup when opening an older
  schema, plus tests. Missing/empty DB backups fail cleanly. Added the
  periodic `BackupScheduler` (`[backup]` enabled/interval_hours/keep) with
  old-copy pruning, diagnostics status and tests.
- **Timeline/clip UX:** playback timeline blocks with zoom and event markers,
  scrub slider with segment seek/play, click-to-play, export form with optional
  redaction, event clip endpoint with configured pre/post-roll
  (`pre_capture_s`/`post_capture_s`), people photo upload/delete and cluster
  merge/promote/delete web actions.
- **ONVIF UI and verification:** Cameras page discovery button, profile lookup
  form and hold-to-move PTZ controls (plus stop) for ONVIF cameras; two virtual
  ONVIF devices over real localhost HTTP with Basic auth, profiles, stream URI
  and PTZ commands (`tests/test_competitive_completion.py`), in addition to
  SOAP fixtures.
- **Mobile/PWA and calibration UI:** manifest, service worker (root scope,
  network-first shell, offline fallback), icon, theme metadata and static
  caching; calibration report API + CLI (`vigil people calibration`) and
  People-page link; Qt Settings page now explicitly points schema-v2 edits to
  web UI/TOML.
- **Provider/matrix verification:** `tools/provider_smoke.py` with real
  NanoDet ONNX now reports CPU **ok**, CUDA **ok**, DirectML **ok**
  (onnxruntime-directml 1.24.4) and OpenVINO **ok** (onnxruntime-openvino
  1.24.1 + openvino 2025.4.1; native DLL path auto-discovered by
  `ort_runtime.py`). Face `inference.device` accepts `auto/cpu/cuda/cuda:N/
  openvino/directml/dml/coreml/rocm/xnnpack` with CPU fallback notes; dlib
  CUDA/cuDNN available. CoreML/ROCm are platform-unavailable here; XNNPACK not
  available; TensorRT listed but no runtime tested. Real InsightFace
  `buffalo_sc` pack verified ready on CPU and auto-selected CUDA; real MQTT
  (3.1.1 QoS1 + retained HA discovery) and SMTP channels verified over real
  localhost sockets.
- **Scale/soak/recording:** synthetic 8-camera 120 s 640x360 5 FPS
  record+analysis soak passed (408 segments, 0.0 s max gap, 4,646 inference
  frames, 17 startup drops, 0 errors, 0.9% CPU, steady RSS growth -0.14% after
  10 s warmup, peak 150.5 MB); 32/64/128-camera short record-only smokes passed
  with 0 gaps/errors and 124/124/140 MB RSS. Fixed parallel worker shutdown for
  large camera farms, real-time `-re` pacing for local-file recording,
  keyframe-safe segment end timestamps, finalize retry noise, and steady-state
  RSS soak evaluation. These are short synthetic smokes, not T1-T4
  certification; 1-hour 4MP/T1 and 24-hour T3/T4 reference-hardware runs remain
  gates.
- **Docker and Windows packaging:** local Docker Desktop 26.0.0 (containerized
  Linux engine) was verified after the host WSL repair: `docker build -t
  vigil:local-verify .`, container `/api/health` `{"ok": true, "version":
  "3.1.0"}` as `uid=10001(vigil)`, and `docker compose config` all passed.
  GitHub Actions `CI` `docker-build` on a real Ubuntu runner also built the
  image and smoke-tested `/api/health`. Rebuilt the Windows Python 3.12
  PyInstaller bundle (348.9 MB), portable zip (133.6 MB) and Inno Setup 6.7.3
  installer (88.6 MB); `release_check.ps1` passed startup/clean-log/artifact
  checks. Clean-VM click-through and signing remain manual.
- **Test suites:** legacy Python 3.9 env 701 passed, 3 skipped (POSIX-only);
  clean Python 3.12.10 and 3.14.0 venvs each 689 passed, 15 skipped (optional
  dlib/InsightFace model tests skipped when absent); includes GUI/e2e and
  real socket tests; JS syntax checked with Node. Local `pip-audit --strict`
  clean after bumping cryptography to `>=50,<52` (clears PYSEC-2026-3552/
  3553/3554 and GHSA-537c-gmf6-5ccf); CI audits frozen third-party
  requirements excluding the editable local package.

Updated P0 verdict: the P0 software feature surface is implemented, and the
local verification now covers clean Python 3.12/3.14 suites, real
CPU/CUDA/DirectML/OpenVINO providers, real NanoDet/InsightFace model packs,
real localhost MQTT/SMTP, real go2rtc, synthetic 8-camera soak plus 32/64/128
record-only smokes, CI Docker build/healthcheck, and built Windows
portable/installer artifacts. Remaining items are external verification gates:
certified T1/T2 1-hour 4MP reference runs and T3/T4 24-hour soaks on reference
hardware, physical ONVIF camera/PTZ interop, macOS/CoreML/VideoToolbox and
Linux/AMD ROCm hardware, Windows clean-VM click-through/signing, optional
liveness model weights (P1), and legal-counsel review of compliance/model
terms. Local Docker Desktop and CI Docker are now verified; an arm64 Docker
image build remains if that distribution claim is needed. Keep the
market-parity claim qualified until those published results exist.

### 13.6 Final review and re-validation (25 December 2026, v3.1.0)

Final documentation, security and performance/optimization pass after 13.5:

- **ChokePoint re-run** with the default `buffalo_s` pack and dlib CNN (models
  fetched to a temporary directory) reproduced the published numbers: P1E
  InsightFace 298/300 embeddings, 100% top-1, EER 1.17% @ 1.06; P1L holdout
  300/300, 100% top-1, EER 0% @ 0.99; held-out video 155/155 known correct,
  0/145 unknown as known (9 uncertain), 0/63 live unknowns as known, 10
  zero-drop / 12 <=1% drop streams at 5 FPS (13.9 ms mean / 17.3 ms p95).
  See [benchmarks.md](benchmarks.md) for the full re-validation block and the
  honest dlib comparison (known 123/155 correct, 10/145 unknown as known).
- **Security review fixes** (details in [security-review.md](security-review.md)):
  channel vault references are now channel-scoped so a channel cannot resolve
  camera credentials or the embedding key; notification `Cookie` headers and
  profile-scoped channel secrets are masked/vaulted; config GET/TOML rendering
  no longer mutates the vault; SecretStore operations are locked; login limiter
  no longer resets all counters under >2048 usernames and caps scrypt password
  input; notification redirects reject HTTPS downgrade/cross-origin and strip
  no credentials; setup loopback mode refuses proxy headers/trust_proxy and
  requires `api.setup_token` behind proxies; HTTP rejects `Transfer-Encoding`,
  closes connections on framing/body errors, adds timeouts and a 256-worker
  cap, hides Python version header, and sets Secure cookies/HSTS behind TLS;
  backup validation requires core tables/schema version and snapshot pruning
  is confined to the snapshots root; ONVIF/camera-test/backup-download actions
  are audited; last-admin invariant is enforced inside the DB transaction;
  scoped API keys cannot escalate auth/API config, create keys or manage
  admins; model verification refuses unpinned entries and model downloads
  reject non-HTTPS redirects; CLI config set/unset routes through vault-aware
  save and redaction covers JSON-quoted secrets.
- **Performance/optimization review fixes** (details in
  [performance-review.md](performance-review.md)): clip redaction uses a
  separate lazy offline backend (with fast mosaic fallback) and bounded
  concurrency, releases both capture/writer on error and no longer does
  full-frame Gaussian blur per frame; recording interval queries gained a
  `(camera_id, end_ts, start_ts)` index; storage cleanup streams orphan sync,
  caches per-camera retention, and batches quota/free-space deletes with one
  total-bytes computation; recording managers subscribe to bus activity only
  for motion/event modes and unsubscribe on stop; SSE/HEAD subscriptions no
  longer leak; MJPEG caches by frame identity and skips unchanged frames;
  `/api/recordings` defaults to a bounded 500 newest segments; snapshots
  stream from disk; static assets cache bytes/headers; capture passes OpenCV
  timeout open parameters, closes failed sources, checks stop after read and
  bounds `state_history`; quality gating skips Laplacian work for small/unsupported
  faces.
- **Documentation/version parity**: supported-version table, local-only/
  network claims, example config face opt-in, packaging defaults
  3.1.0, architecture (threads/processes/schema v6), platform/installer/
  launchd notes, dependency/CI matrix docs, licence bundle (NanoDet notice +
  7 model notices), issue templates, broken links (`docs/notifications.md`
  added), and historical labels are aligned with the v3.1.0 code. CI now
  builds linux/amd64 + linux/arm64 Docker images (buildx/QEMU), audits
  minimum-constraint dependencies, and runs Linux arm64 in Debian 13/Ubuntu
  24.04/26.04 containers.
- **Test suites after fixes**: legacy Python 3.9.23 705 passed, 3 skipped;
  clean Python 3.12 and 3.14 693 passed, 15 skipped each; license check 18
  components/7 model notices; `pip-audit --strict` clean. 8-camera 60 s
  synthetic soak re-run passed (208 segments, 0 gap, 0 errors, steady RSS
  -1.12%).
- **Local Docker not re-run in the final pass**: the Docker Desktop daemon on
  this review host returned `Internal Server Error` on the named pipe
  (`no connected NIC` in backend logs) even after restarts; the earlier
  Docker 26.0.0 build/healthcheck evidence in 13.5 remains the last local
  verification. The new buildx/QEMU amd64+arm64 build runs in CI.
- **Remaining external gates are unchanged** from 13.5: certified T1/T2 1-hour
  4MP runs, T3/T4 24-hour soaks on reference hardware, physical ONVIF/PTZ
  hardware, macOS/CoreML/VideoToolbox and Linux/AMD ROCm hardware, Windows
  clean-VM click-through/signing, optional liveness model weights (P1), and
  legal-counsel review. These are verification gates, not hidden P0 software
  work; the market-parity claim stays qualified until published.

### 13.7 Release 3.2.0 (25 December 2026)

Release scope: the final security/performance/documentation review fixes
(13.6), usability guide (`docs/real-world-usage.md`), CLI setup data-dir/secret
fix and next-step guidance, version/artifact sync, and the honest market-fit
statement. Schema v6 and config schema 2 are unchanged, so upgrades are in
place with pre-migration backups.

- **Verification**: legacy Python 3.9.23 705 passed/3 skipped; clean Python
  3.12 and 3.14 693 passed/15 skipped each; license check 18 components/7
  model notices; SBOM regenerated; pip-audit clean; ChokePoint/held-out
  numbers unchanged; 8-camera 60 s soak pass; headless setup→serve→login→pages→
  add camera→record→clip export→backup→diagnostics end-to-end smoke pass.
- **Windows artifacts** (clean Python 3.12.10, PyInstaller 6.22.3, PySide6
  6.12.1, onnxruntime 1.32.0 CPU, OpenCV 4.11.0.86, cryptography 51.0.1):
  bundle 348.9 MB; `Vigil-portable-3.2.0.zip` 133.6 MB SHA256
  `3F0DA4546C2090770E8B6386092F499059674E329A83589BA3019886D85DA231`;
  `Vigil-3.2.0-setup.exe` 88.7 MB SHA256
  `E72644A3E6EA9060A69EB62AB335D0097E7B69881DD2931FEBF95D561C6D1DC8`;
  `release_check.ps1` passed (unsigned, clean-VM click-through manual).
- **Docker**: local daemon remained unreachable on this host (named-pipe
  `Internal Server Error` / backend `no connected NIC`), so local image build
  was not re-run; CI builds linux/amd64 + linux/arm64 via buildx/QEMU.
- **Honest fit**: see [real-world-usage.md](real-world-usage.md) — good fit
  for home lab/small local sites (1–16 cameras) with appropriate hardware,
  calibration and pilot; conditional for small office/clinic/retail with
  caveats; poor fit for multi-site/enterprise/64+ certified scale, forensic
  chain-of-custody, and any claim requiring liveness/2FA/physical ONVIF/24h
  reference-hardware certification. External verification gates remain those
  in 13.5/13.6.

### 13.8 Release 3.3.0 (25 December 2026)

Release scope: consolidated the locally-actionable v3.3-v3.6 competitive-plan
backlog into the "batteries-included NVR" release.

- **Media/recording:** Docker/Linux/Windows default extras and FFmpeg install,
  `record.ffmpeg_bin`, `diagnostics.media`, gated stream-copy motion/event
  recording, honest OpenCV fallback, license-gated model manager/Models page
  and frozen `vigil-cli.exe`.
- **UI/remote/security:** sidebar/topbar UI, camera/people/user/notification CRUD
  and settings tabs preserving includes/profiles/secrets, canvas `/zones`
  polygon/rule editor with validated CRUD and browser E2E, authenticated
  same-origin restream proxy with MJPEG fallback and WebSocket `501`,
  per-user TOTP/2FA with schema v7 pre-migration backup and
  `api.allowed_hosts`.
- **Interop/analytics/tooling:** FFmpeg hardware-decode source and probe,
  ONVIF WS-Security UsernameToken, class-aware stable object tracking,
  provider/object/decode/ONVIF probes, RTSP farm and soak tier gates,
  liveness honesty (`validated: false`), capability matrix, reports index and
  browser/provider CI workflows.
- **Verification (local, 25 Dec 2026):** full face-capable Python 3.12.10 env
  pytest **769 passed, 8 skipped**; browser E2E/visual review passed; license
  check **21 components / 7 model notices**; SBOM and JS syntax checks passed;
  full `pip-audit` reports only Pillow 13.0.0 `CVE-2026-137940` (no fixed
  release; optional InsightFace/scikit-image chain). Windows bundle 584.4 MB
  with PyAV/ONNX Runtime/InsightFace/pywin32 and 0 `.onnx`/`.dat`;
  `Vigil-portable-3.3.0.zip` 252.8 MB SHA256
  `D9BD78BBF2C3E00C80B25ABF8BB430C43613365CB80BB90DBE6B6E98433A3250`;
  `Vigil-3.3.0-setup.exe` 177.6 MB SHA256
  `6ABD0EEBAFE5E0DBE19857EF09CEE356328ACAB70E77B168F3DA89195751A304`;
  `release_check.ps1` passed (unsigned; clean-VM/service boot manual).
- **Remaining external gates:** T1-T4 1h/24h reference-hardware certification,
  physical multi-vendor ONVIF/PTZ and hardware-decode runs, validated liveness
  model, clean-VM installer/service boot and signing, local Docker (daemon
  unreachable here; CI buildx covers amd64/arm64), direct go2rtc fetch/WebRTC
  E2E (host trust-store SSL error here), and legal/counsel review. See
  [releases/3.3.0.md](releases/3.3.0.md) and
  [capability-matrix.md](capability-matrix.md).

### 13.10 Release 3.3.2 (26 December 2026)

UI, branding and release-hardening refresh on top of 3.3.1:

- **Interface:** neutral graphite desktop/web palette, off-white/dark-neutral
  primary buttons, high-contrast whitish grid/panel hairlines, 4px spacing and
  consistent 8/12px radii, clear hover/focus/pressed/checked feedback, 4px
  desktop splitters and brighter live tile outlines; existing Frigate-style
  layouts preserved.
- **Fixes:** People add-person gallery overlap, Models action-cell spacing,
  Zones & Rules toolbar/status separation, desktop People threshold clipping
  and toolbar checkbox alignment; light/dark theme token cleanup.
- **Branding/docs:** processed supplied emblem/wordmark into transparent
  web/desktop/PWA/ICO assets and wired them through the UI, tray/window,
  PyInstaller, Inno Setup, package data and README; replaced README Events/
  Settings screenshots with new Live (four `data/live-videos/` clips with
  Resident/Unknown overlays), Events, People and Models captures; refreshed
  `docs/DESIGN.md` and all release/version docs.
- **Verification:** full suite **788 passed, 4 skipped**; browser **3 passed**;
  license check 22 components / 7 model notices; SBOM and JS syntax checks
  pass; frozen GUI health `3.3.2` + login 200; `release_check.ps1` passed.
  Bundle 580.3 MB (CPU dlib, no PIL, 0 weights); portable 250.1 MB SHA256
  `DB91B7ACA1F3FDA0835375060D559D1745F1130E3D04D9DE1730ACC106D64FAE`;
  installer 177.2 MB SHA256
  `1F8AF3F4D2E0BA35DF955E30A06296F43CA1D1BB875B7E596E848172C958EA81`.
- External gates remain unchanged: T1-T4 reference-hardware certifications,
  physical multi-vendor ONVIF/PTZ and hardware decode, validated liveness
  model, signed/clean-VM service boot, local Docker host, legal review.

### 13.9 Release 3.3.1 (25 December 2026)

Patch release addressing the 3.3.0 review feedback:

- **Desktop/out-of-box:** first-run wizard in the Qt app, masked `*` password
  prompt for CLI setup, Frigate-style desktop shell (slim icon rail, top bar,
  rounded cards, Live tile pill overlays, Events snapshot gallery with metric
  pills), top-bar Open Web UI button and installer `Vigil (Web UI + Desktop)`
  Start-menu shortcut (`Vigil.exe --web`).
- **go2rtc/WebRTC:** authenticated proxy now tunnels WebSocket upgrades; real
  go2rtc v1.11.0 stream page and `/api/ws` signaling verified through Vigil
  (101 + JSON). Fetch script fixed to extract `go2rtc_windows_amd64.exe`;
  `restream.public_host` configures external WebRTC listen/candidate.
- **Security/packaging:** PyInstaller excludes `PIL` (no Pillow in release
  artifact; CVE-2026-137940 remains only in optional developer InsightFace
  env); CPU dlib 20.0.1 installed/bundled; license check 22 components / 7
  model notices.
- **CI:** fixed platform FFmpeg test paths, tomlkit 0.12 empty/None config
  saves, tests/gui collection without PySide6, and provider-smoke `onnx` dev
  dependency.
- **Verification:** 786 passed, 4 skipped (dlib installed); frozen GUI health/
  login verified; real go2rtc WebSocket relay verified; `release_check.ps1`
  all checks including no bundled Pillow. Artifacts: bundle 578.2 MB;
  portable 247.9 MB SHA256
  `C2CAB7A433330FFD6EC5DDC3A3E17D8F0C5D6F9CA005E5D9C21DAFB45BADACDA`;
  installer 174.9 MB SHA256
  `EE5DBEA00A4F1FF2F3699012EEE41AE04B1AF6511EA7CCAECF01CD68828410CF`.
- External gates remain: T1-T4 reference-hardware certifications, physical
  multi-vendor ONVIF/PTZ and hardware decode, validated liveness model,
  signed/clean-VM service boot, local Docker host, legal review.
