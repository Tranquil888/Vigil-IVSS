# Vigil market analysis and improvement plan (historical baseline)

> **Historical document — superseded by [docs/competitive-plan.md](competitive-plan.md).**
> This analysis was written against Vigil 2.3.0 on 2026-12-24 and is kept for
> market-research provenance. The capability table below describes 2.3.0, not
> the current 3.2.0 product (recording/playback, web UI/API, ONVIF, notifications,
> object/rules, auth/RBAC/audit, PWA and packaging have since been implemented).

Date: 2026-12-24. Baseline: Vigil 2.3.0 (README, `docs/`, source tree, 515 tests).
External research: vendor documentation, pricing pages, release notes and market
reports retrieved December 2026. Prices and features change; treat figures as
order-of-magnitude comparisons, not quotes.

## 1. What Vigil actually is today

A single-process, local-only Python application for a small number of cameras
whose primary job is **knowing who is in front of a camera**:

- Live view grid and single-camera view (Qt desktop), motion-gated face
  detection and recognition (dlib HOG/CNN + 128-d ResNet, or optional
  InsightFace SCRFD + ArcFace 512-d), tracklet voting, unknown-visitor
  clustering, per-person thresholds and watchlist flags, custom roles.
- People gallery with photo enrollment, rebuildable embeddings, events log with
  snapshots, CSV export, desktop toast notifications.
- Local storage only: SQLite WAL, encrypted camera secrets (DPAPI / Fernet),
  bounded queues, drop-oldest inference queue, verified display-latency
  invariant, honest degradation when models/GPU/CUDA are missing.
- Headless Linux host (`vigil serve`, systemd unit, hardened installer, CLI)
  sharing the same application context as the desktop GUI.
- Strong engineering discipline for its size: latency tests, calibration
  methodology, held-out validation, measured stream capacity (12-14 streams at
  5 analysis FPS on an RTX 3050), pinned model downloads, explicit license
  acceptance for InsightFace weights (non-commercial research only).

What it is **not** (capability inventory confirmed in source):

| Capability expected from an NVR/VMS | Vigil 2.3.0 |
|---|---|
| Continuous video recording, playback, retention | No - snapshots only |
| ONVIF/RTSP camera discovery and management | No - manual sources |
| Web UI, mobile apps, remote access | No - Qt desktop or CLI only |
| Email, push, webhook, MQTT notifications | No - desktop toast only |
| Object/person/vehicle detection | No - motion + faces only |
| LPR, intrusion/line-crossing, loitering, audio | No |
| Multi-user, roles/permissions, audit trail | No |
| Multi-site, failover, redundancy | No |
| Hardware breadth (OpenVINO, Coral, Hailo, TensorRT) | CUDA or CPU only |
| REST/API integrations | No public API |

## 2. The four segments

### 2.1 Commercial enterprise VMS

Representatives: Milestone XProtect, Genetec Security Center, Avigilon
Unity/Alta (Motorola), Bosch BVMS, plus analytic layers such as BriefCam.

- Scale: hundreds to tens of thousands of cameras, multi-site recording
  servers, failover, storage tiering, mobile clients; open camera ecosystem and
  marketplace integrations.
- AI: object/person/vehicle/face/plate analytics, appearance search, forensic
  synopsis, natural-language search, often sold as separate licenses or
  channels.
- Commercial terms: perpetual device licenses plus base license and annual Care
  plans. 2026 US reseller listings put XProtect per-camera device licenses
  roughly between $177 (Professional+) and $345 (Corporate), with base
  licenses from a few hundred to a few thousand dollars.
- Buying center: integrators, security operations teams, compliance and
  multi-site operators.

Verdict: **not a competition Vigil should enter.** Vigil has none of the
table-stakes (recording, playback, RBAC, multi-site, integrations) and no
partner channel. The face-recognition quality is not a differentiator against
Avigilon Appearance Search/BriefCam-class products.

### 2.2 Commercial PC-based NVR / VMS for small and mid sites

Representatives: Blue Iris 6 (Windows), Nx Witness / Wisenet WAVE / DW
Spectrum (same C++ core, cross-platform), Synology Surveillance Station
(bundled with NAS), plus vendor NVR apps from Hikvision/Dahua/Reolink/UniFi.

- Blue Iris 6: Windows desktop, one-time license in the $70-$100 range (single
  PC, up to 128 cameras; commercial-use subscription exists around $40/month),
  built-in AI engine with custom ONNX/YOLO object detection, tracking,
  counting, facial recognition and ALPR. Long-lived, large camera support.
- Nx Witness: C++ server/client, Windows/macOS/Linux, 1,000+ integrations,
  strong ONVIF/RTSP camera handling, recording, failover, web/mobile clients,
  quote-based licensing. Also OEM'd by Hanwha/Digital Watchdog.
- Synology Surveillance Station: 2 free licenses on NAS, per-channel license
  packs (roughly $50-$60/camera), recording/playback, mobile apps, ONVIF.

Verdict: Vigil is comparable only on the face-recognition surface, where it is
actually stronger than most of these out of the box (calibrated ArcFace
embeddings, tracklet voting, unknown grouping, per-person thresholds).
Everything else - recording, camera compatibility, remote access, scale,
packaging, maturity - is 1-2 generations behind. Blue Iris runs circles around
Vigil on channels and features; Nx Witness is a different class of software.

### 2.3 Open-source NVRs

Representatives: Frigate (MIT, dominant), ZoneMinder (GPL, legacy leader),
Shinobi, Viseron, MotionEye, plus Agent DVR (free personal / paid business).

- Frigate is the benchmark. Docker-first, real-time object detection on CPU,
  Coral, Intel OpenVINO, ONNX (NVIDIA/AMD), Hailo, Rockchip; 0.16 added
  built-in face recognition (FaceNet-style embeddings, local, less accurate
  than ArcFace), license plate recognition, semantic search, generative-AI
  descriptions, recording with retention, Go2RTC restreaming, web UI, MQTT/
  webhooks, Home Assistant integration, optional Frigate+ models (~$50/yr).
  ~38k GitHub stars in 2026; large community and add-on ecosystem.
- ZoneMinder: 20+ years, broad camera compatibility and events/recording,
  historically weak AI, heavy UI, dedicated user base.
- Shinobi / Viseron / MotionEye: smaller communities; Viseron is Python-native
  with clean detector abstraction and Home Assistant alignment.

Where Vigil is genuinely ahead of Frigate:
1. **Face recognition depth and honesty**: ArcFace 512-d via InsightFace beats
   Frigate's FaceNet-style embedder in the measured local tests; Vigil ships
   leave-one-out calibration, held-out validation, per-person thresholds,
   unknown cluster grouping and explicit failure reporting.
2. **Latency architecture**: strict invariant that display never queues behind
   inference, covered by tests. Frigate separates detection from recording too,
   but its browser stream path depends on Go2RTC/WebRTC and network conditions.
3. **Desktop-first console + hardened headless Linux installer** with systemd,
   encrypted secrets, signed/pinned downloads. Frigate is Docker/Home-Assistant
   oriented.
4. **dlib fallback and Windows-native packaging** for users without Docker.

Where Frigate is far ahead: everything else - object detection (its core
purpose), recording/playback, restreaming for browsers/mobile, hardware
accelerator breadth, semantic search, notifications/integrations, Docker
distribution, community and model supply chain (Frigate+ commercial component).

Honest verdict: **as a general open-source NVR Vigil cannot win.** It can win a
sub-niche: users who need *accurate, calibrated known-person recognition* on a
handful of cameras and value a local desktop console or hardened Linux host,
not object detection or mass deployment.

### 2.4 Cloud / SaaS platforms

Representatives: Verkada, Rhombus, Eagle Eye Networks, Envoy/access-control
convergence, plus consumer Ring/Nest/Arlo/Wyze.

- Hardware + recurring license model: Verkada roughly $700-$5,000+ per camera
  and about $249/camera/year (5-year bundles available); Rhombus roughly
  $149/camera/year for Professional; Eagle Eye cloud VMS sells per camera per
  month, camera-agnostic (works with existing ONVIF cameras) with analytics
  add-ons.
- Value: zero-touch provisioning, automatic updates, cloud recording/retention,
  mobile apps, AI people/vehicle/face/plate/gun detection, natural-language
  search, multi-site dashboards, unlimited users, warranties and support.
- Market: VSaaS is growing ~15-22% CAGR (roughly $6-8B in 2026 to $12-16B by
  2031-2032), still a minority of installations versus on-premise, with hybrid
  as the compromise for data-sovereignty requirements.

Honest verdict: Vigil is the antithesis of SaaS - no cloud, no remote access,
no recurring revenue. It cannot compete on convenience, updates or support. It
can only play the **privacy / data-sovereignty / offline-compliance** card, and
only once it has a self-hosted web/mobile interface that works over LAN or VPN.

## 3. Honest overall opinion

1. **Vigil is a well-engineered face-recognition appliance, not a VMS.** The
   code quality, test discipline, latency invariant, calibration honesty and
   graceful degradation are above what most projects of this size achieve.
   That engineering is a real asset - but it currently serves a narrow feature
   set. Compared with Frigate or Blue Iris, Vigil is a feature subset.
2. **The market is crowded and Vigil is late.** Frigate owns open-source AI
   NVR; Blue Iris owns cheap Windows NVR; Nx/Synology own commercial small-site
   NVR; Verkada/Rhombus own the cloud experience; Milestone/Genetec own
   enterprise. A generic "another NVR" entry fails.
3. **The defensible wedge is accurate, local, privacy-first known-person
   recognition for 1-16 cameras**, sold on calibration quality, no cloud, no
   telemetry, explicit failure modes, and a clean desktop/Linux deployment.
   Even this wedge is narrowing: Frigate 0.16 added face recognition and LPR,
   and Blue Iris has face recognition through its AI engine.
4. **The single biggest product gap is video recording/playback.** Without it,
   Vigil is not a surveillance system most buyers can adopt; a snapshot per
   event does not replace recorded footage. This must be fixed before any
   marketing as an NVR.
5. **The single biggest business risk is model licensing.** InsightFace
   pretrained weights are non-commercial research only; dlib's models have
   their own terms. MIT code does not make the product commercially shippable.
   Either obtain commercial-friendly weights or position strictly as a
   non-commercial/personal tool with user-supplied models.
6. **A second strategic option is OEM/SDK rather than end-user product:** the
   face analysis pipeline (detection, alignment, ArcFace embeddings, tracklet
   voting, calibration, unknown clustering) could be exposed as a local service
   or plugin that Frigate, Blue Iris, Nx Witness or Home Assistant users adopt
   for better recognition - a much smaller surface to maintain and a clearer
   differentiator than rebuilding a whole NVR.

## 4. Improvement plan

Target: become competitive in the **privacy-first local face recognition
appliance** niche for small sites (1-16 cameras; Windows desktop or headless
Linux), and optionally as a recognition module for other NVRs.

### Phase 0 - positioning and legal (1-2 weeks)

- Choose the niche and write a one-page product statement: "accurate local
  face recognition and known-person alerting for small sites, with honest
  calibration and no cloud."
- Resolve model licensing: evaluate commercially redistributable face
  recognition weights (e.g. licensed ArcFace training, commercially licensed
  packs, or open weights with permissive terms); otherwise keep InsightFace
  strictly opt-in with user-supplied licensed weights and state non-commercial
  use clearly in UI and docs. Update `docs/insightface.md`, README and setup.
- Decide whether the deliverable is an end-user app, an OEM module, or both.

### Phase 1 - make it a usable surveillance product (8-12 weeks)

Priority order; each item must keep the display-latency and drop-oldest
invariants intact.

1. **Continuous recording and playback.** Per-camera ring/segment recorder
   (remux H.264/H.265 from RTSP via FFmpeg/OpenCV without re-encoding where
   possible; fallback re-encode), configurable retention by days and disk GB,
   storage quota alerts. Event-linked clips with pre/post roll (reuse the
   existing preroll idea for video segments). Playback view in the UI with
   timeline markers for events. This alone moves Vigil from "recognizer" to
   "NVR".
2. **Web UI and REST API.** Local-only HTTP server (e.g. embedded ASGI app)
   serving the same views (live, events, people, settings, playback) to modern
   browsers and mobile; session auth with hashed passwords (Argon2/bcrypt),
   optional TLS, API tokens for automation. Keep Qt desktop optional; this makes
   the headless Linux host actually usable. Stream through a decoupled path
   (HLS/WebRTC or MJPEG preview) so the display invariant still holds.
3. **Camera management.** ONVIF WS-Discovery and profile probing, automatic
   sub/main stream selection, RTSP URL templates by vendor, connection test,
   per-camera resolution/bitrate info. Keeps secrets encrypted as today.
4. **Notification channels.** Email (SMTP), webhook, MQTT (Home Assistant
   compatible), ntfy/Telegram/push, plus per-person/per-role/per-zone routing
   and quiet hours. Persist delivery status as notifications already are.
5. **Storage and health operations.** Disk space monitor and pruning, database
   backup/restore, camera offline/online alerts through all channels,
   Prometheus-style `/metrics` and a simple status page.

### Phase 2 - recognition leadership (8-12 weeks)

6. **Person/object pre-detection.** Add a small YOLO (ONNX) person detector
   as a configurable gate before face detection: crops person regions, creates
   person/vehicle events, reduces face false positives, and makes Vigil legible
   next to Frigate/Blue Iris. Keep motion-only mode as a fallback.
7. **Inference throughput and hardware breadth.** Batch all faces in a frame
   into one embedding call; support ONNX Runtime providers beyond CUDA/CPU
   (OpenVINO, DirectML, CoreML, TensorRT, ROCm) and optionally Hailo/Coral for
   detection; multiple inference workers or per-camera sharding; benchmark and
   publish a capacity matrix (target 32-64 cameras at 5 FPS on a mid-range GPU
   for face-free scenes, 16-24 with one face per frame).
8. **Anti-spoofing and face quality.** Passive liveness (e.g. MiniFASNet-style
   ONNX model) to reject printed photos/phone screens; pose/blur/occlusion
   scoring already partly present - expose it in review UI and docs.
9. **Gallery workflow.** Bulk photo import, merge/split unknown clusters,
   one-click "promote stranger to person" with the best snapshot, review queue
   for uncertain tracklets, enrollment quality feedback, suggested threshold
   recalibration from the live database. Multi-photo per person already exists;
   make it usable at scale.
10. **Validation and transparency.** Publish reproducible accuracy and
    false-positive reports from user-representative sets; exposure of
    per-decision evidence (scores, votes, margins) in the UI for audit.

### Phase 3 - productization and trust (6-8 weeks)

11. **Distribution.** Docker image and compose file for the headless server,
    signed Windows installer with auto-update channel, ARM64 Linux packages,
    one-command evaluation stack with sample videos.
12. **Access control and audit.** Multi-user accounts with viewer/operator/admin
    roles, audit log of logins, config changes, exports and deletions, API keys,
    optional 2FA. Required by any serious site and by privacy regulations.
13. **Reliability.** Graceful DB migration tests, crash recovery, watchdogs,
    retention/backup drills, config export/import, and an explicit data
    lifecycle (what is stored, where, how deleted) for compliance.
14. **Documentation and demos.** Quickstart with a sample camera, FAQ versus
    Frigate/Blue Iris, supported camera list, sizing guide, security model
    update.

### Phase 4 - go-to-market options (parallel, ongoing)

- **Option A - end-user product:** free MIT core + paid support or hosted
  installer/service; target privacy-sensitive small businesses, clinics,
  offices, home labs, and EU/data-sovereignty buyers. Price one-time or
  low-cost annual support; never per-camera cloud lock-in.
- **Option B - OEM/SDK:** expose recognition as a local API/plugin (detection,
  embeddings, calibration, tracklet decisions) for Frigate/Blue Iris/Home
  Assistant/Nx Witness. Smaller scope, stronger differentiation, faster
  adoption; reuses the strongest code.
- **Option C - hybrid fallback:** remain a free non-commercial project; do not
  spend on NVR features that Frigate already does better. Only worth it if the
  goal is learning/portfolio rather than adoption.

### What not to do

- Do not build enterprise VMS features (multi-site failover, access control
  suites, operator walls).
- Do not build a cloud SaaS or sell cameras.
- Do not chase 100+ camera scale before recording, web UI and ONVIF are solid.
- Do not add features that put model calls or disk writes on the display path;
  every phase must keep the latency and queue invariants tested.
- Do not ship InsightFace weights or claim commercial readiness while their
  non-commercial license applies.

### Success metrics

- Phase 1: a new user can add an ONVIF/RTSP camera from a browser, view live
  video, record continuously, find an event and play its clip, and receive an
  email/webhook alert - without touching a config file or Qt.
- Phase 2: published benchmark of 16-24 cameras at 5 FPS with one face each;
  liveness rejects printed-photo spoofing in a documented test; unknown-cluster
  promotion works end-to-end.
- Phase 3: signed installer + Docker image; 2 users with different roles see
  different actions; audit log records changes; backup/restore verified.

### If only four weeks are available

1. Resolve model licensing position (1 week).
2. Add RTSP segment recording + event-linked clips and a basic playback page
   (2 weeks).
3. Add a minimal local web UI read-only live/events view plus webhook/email
   notification (1 week).
Everything else waits.
