# Benchmarks and scale validation

Measurements are engineering data for the exact hardware, OS, dependency
versions and commands recorded with each run. Do not treat these numbers as
T1-T4 certification unless a 24-hour soak run is included.

## Baseline (v3.0/v3.1 implementation milestone)

The existing performance review records the following local measurements on
2026-12-23/24 (see [performance-review.md](performance-review.md) for full
methodology; `dlib-env` was the historical local environment):

| Measurement | Result |
|---|---|
| Gallery `min`, 1,000 people x 3 photos | ~0.725 ms/query |
| Gallery `top3_mean`, same gallery | ~1.199 ms/query |
| DB writer, motion event bursts | ~33k events/s bulk path |
| Display tile refresh, reused frame | ~0.002 ms (no copy) |
| InsightFace `buffalo_s` 5 FPS streams, RTX 3050 8 GB | 12-14 streams with <=1% drops |
| Four-camera 1080p probe display p95 | 47 ms |

These were measured before the new recording/web modules were added; the
display path (`LatestFrame`, drop-oldest inference queue) is unchanged by the
new code, and the latency invariant tests remain the blocking regression gate.

## Reproduce locally

Use a supported Python 3.12-3.14 interpreter (`.\.venv\Scripts\python.exe`
after `pip install -e ".[gui,dev]" -c constraints\recommended.txt`); the
historical `dlib-env` Python 3.9 checkout is only for local GPU/dlib runs.

```powershell
# Unit/perf harness
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe tools\core_benchmark.py

# Synthetic recording + analysis benchmark (small smoke; tune size/cameras)
.\.venv\Scripts\python.exe tools\scale_benchmark.py --cameras 2 --seconds 5 --json

# Bounded soak report
.\.venv\Scripts\python.exe tools\soak_test.py --cameras 2 --seconds 60 --output soak.json

# Provider availability and optional tiny ONNX smoke
.\.venv\Scripts\python.exe tools\provider_smoke.py --json --models-dir models

# Storage sizing example (4 cameras, 2 Mbps, 30 days = 2,592 GB decimal)
.\.venv\Scripts\python.exe tools\disk_calculator.py --cameras 4 --bitrate-mbps 2 --days 30
```

## Completion verification (25 December 2026, v3.1.0)

Local host: Windows 11 (10.0.22631), 16 logical CPUs, NVIDIA RTX 3050 8 GB,
68.6 GB RAM, Docker CLI 26.0.0. Local legacy tests run on the repository's
Python 3.9.23 environment; clean compatibility venvs use Python 3.12.10
(OpenCV 4.11.0.86, PySide6 6.12.1, cryptography 51.0.1) and Python 3.14.0
(OpenCV 5.1.0.95, PySide6 6.12.1, cryptography 51.0.1).

- **Provider matrix** (`tools/provider_smoke.py --onnx-model <nanodet.onnx>`):
  CPUExecutionProvider **ok** and CUDAExecutionProvider **ok** with ONNX
  Runtime GPU 1.19.2; DmlExecutionProvider **ok** with
  onnxruntime-directml 1.24.4; OpenVINOExecutionProvider **ok** with
  onnxruntime-openvino 1.24.1 + openvino 2025.4.1 (native `openvino.dll`
  directory auto-discovered). CoreML/ROCm are platform-unavailable on this
  Windows/NVIDIA host; XNNPACK is not available in these wheels; TensorRT is
  listed by the GPU wheel but no TensorRT runtime was exercised. dlib probe
  reports CUDA/cuDNN available (legacy 68-point landmark file present).
- **Real NanoDet** NanoDet-Plus 1.5x 416 ONNX (SHA256 verified, 3,800,954
  bytes): loaded on `CUDAExecutionProvider` with 6 outputs (3 class maps + 3
  box maps) and decoded correctly; on an 810x1080 street image it found 5
  objects (person 0.775, bus 0.642, three more persons 0.37-0.49) at **10.2 ms
  p50 / 10.8 ms p95** per 416x416 detect after warmup; blank image 0 false
  detections. Earlier random 640x480 probe: 33.1 ms p50 / 47.9 ms p95. The
  downloaded test image and model were temporary and are not bundled.
- **Real InsightFace** `buffalo_sc` pack (14.3 MB archive fetched to a temp
  directory, not bundled): `CPUExecutionProvider` ready with `can_embed=True`;
  `device="auto"` selected `CUDAExecutionProvider` with `cuda=True`; blank
  96x96 frame returned no faces.
- **Core hot-path benchmark** (`tools/core_benchmark.py`): gallery `min`
  0.756 ms/query, `top3_mean` 1.434 ms/query; pipeline process 0.247 ms/frame;
  display tile new 1080p frame 0.014 ms and cached same frame 0.002 ms; DB
  writer 27,178 events/s (motion no-dedupe) and 4,024 events/s (dedupe);
  reader indexed queries 1.3-2.1 ms.
- **8-camera synthetic soak** (`tools/soak_test.py --cameras 8 --seconds 120
  --fps 5 --width 640 --height 360`): **pass**. 120.4 s, 408 segments (26.5 MB),
  0.0 s max segment gap, 4,646 inference frames, 17 queue drops during the
  startup window, 0 errors, 0.9% CPU. RSS rose from 102.4 MB at process start
  to 149.0 MB at end during one-time warmup; after the 10 s warmup baseline,
  steady-state growth was **-0.14%** (peak 150.5 MB). This is a 2-minute
  synthetic run, **not** a 1-hour/T1 certification.
- **32/64/128-camera record-only smokes** (`scale_benchmark.py --mode record`;
  local synthetic files paced to real time with FFmpeg `-re`):
  - 32 cameras, 5 s, 320x180: 96 segments, 0.0 s gap, 0 errors, 16.8% CPU,
    124.2 MB RSS.
  - 64 cameras, 4 s, 160x120: 128 segments, 0.0 s gap, 0 errors, 46.1% CPU,
    124.1 MB RSS (parallel shutdown fix removed per-camera timeout warnings).
  - 128 cameras, 3 s, 160x120: 491 segments, 0.0 s gap, 0 errors, 64.9% CPU,
    140.5 MB RSS.
  These are short record-only smoke checks, not 24-hour T2-T4 certification
  and not 4MP H.264 RTSP streams.
- **Real MQTT/SMTP localhost socket tests**: MQTT channel delivered QoS1
  PUBLISH with PUBACK and retained Home Assistant discovery once against a
  local MQTT 3.1.1 socket broker; SMTP channel delivered a message through a
  local SMTP socket server. TLS/auth behavior remains covered by unit mocks.
- **Actual go2rtc Windows binary** (downloaded outside the repository) started
  through `Go2RtcManager` on loopback, parsed the generated Windows-path
  camera config, served `/api/streams` on `127.0.0.1:1984`, and stopped cleanly
  with config removal; MJPEG fallback remains available when the binary is
  absent (including Docker default).
- **ONVIF**: two virtual ONVIF HTTP devices with Basic auth, profiles, stream
  URI and PTZ were exercised over real localhost HTTP; the web Cameras page
  now also exposes discovery, profile lookup and hold-to-move PTZ controls.
- **Docker**: after the host WSL backend was repaired, local Docker Desktop
  26.0.0 (containerized Linux engine) was verified: `docker build -t
  vigil:local-verify .` succeeded, `docker run` on `127.0.0.1:18080` returned
  `/api/health` `{"ok": true, "version": "3.1.0"}` as `uid=10001(vigil)`, and
  the smoke container was removed; `docker compose config` is valid. The
  GitHub Actions `CI` workflow's `docker-build` job on a real `ubuntu-latest`
  runner also built the headless image and smoke-tested the container
  `/api/health` endpoint. Do not restart/kill Docker Desktop or WSL casually;
  see [development.md](development.md) §6.
- **Windows packaging**: rebuilt on clean Python 3.12.10 with PyInstaller
  6.22.3, PySide6 6.12.1, onnxruntime 1.32 (CPU), OpenCV 4.11.0.86 and
  cryptography 51.0.1 (no dlib/CUDA DLLs or model weights bundled). Bundle
  `dist\Vigil` 348.9 MB; portable zip 133.6 MB SHA256
  `C9DC2017BA2D4527D4B0EFD19D2E54318A779382F4C87245EA470F9671A93E97`;
  Inno Setup 6.7.3 installer 88.6 MB SHA256
  `41E3B52731CA3D7ECBFD1ECD5773AB97032FC217C3EBCE97C2264DCE387675FF`.
  `scripts/release_check.ps1` passed executable, bundle size, portable zip,
  installer, isolated offscreen start (alive after 8 s), clean stderr, run log
  and no `app.unhandled`. Clean-VM click-through/signing remain manual.
- **Full test suites** (before the final review pass): legacy Python 3.9.23
  environment **701 passed, 3 skipped** (POSIX-only permission tests); clean
  Python 3.12.10 venv **689 passed, 15 skipped**; clean Python 3.14.0 venv
  **689 passed, 15 skipped** (optional dlib/InsightFace model tests skip when
  those packages/models are absent). Suites include offscreen GUI/e2e tests
  and real localhost MQTT/SMTP socket tests; JS syntax was checked with Node.
  After the final review pass the counts are **705/3** and **693/15** (see the
  re-validation section below).

## Final review re-validation (25 December 2026, v3.1.0)

Re-run after the deep documentation, security and performance review fixes on
the same Windows host (RTX 3050 8 GB):

- **ChokePoint re-validation** with the default `buffalo_s` pack and dlib CNN
  (models fetched to a temporary directory, never committed):
  - P1E (25 people x 12): InsightFace **298/300** embeddings, **100% top-1**,
    EER **1.17% @ 1.06**, default known 1.00 accepts **96.6% genuine / 0%
    impostors**; dlib CNN **272/300**, **98.2% top-1**, EER **8.27% @ 0.30**.
  - P1L holdout: InsightFace **300/300**, **100% top-1**, EER **0% @ 0.99**,
    known 1.00 accepts **100% genuine / 1.0% impostors**; dlib CNN **292/300**,
    **100% top-1**, EER **8.56% @ 0.28**.
  - Held-out video validation (`tools/recognition_validation.py`): InsightFace
    known frames **155/155** correct (0 wrong id, 0 as unknown), unknown frames
    **0/145** as known (**9 uncertain**, 136 correct unknown), tracklet level
    **7/7** known correct and **0/8** unknown as known; live-video unknown
    identities **0/63** as known; synthetic non-face **0/60** and background
    **0/96** false positives; measured service mean **13.9 ms**, p95 **17.3 ms**
    → **10 streams** zero-drop, **12** at <=1% drops, **14** at <=5% drops at
    5 FPS with queue 4. dlib CNN same split: known frames 123/155 correct
    (32 uncertain, 0 wrong id), unknown 10/145 as known, tracklet unknown 1/8
    as known — the accuracy gap is reported honestly rather than hidden.
- **Core hot-path benchmark** (`tools/core_benchmark.py`): gallery `min`
  0.741 ms/query, `top3_mean` 1.257 ms/query; pipeline 0.268 ms/frame;
  display tile new 1080p 0.011 ms / same frame 0.002 ms; writer 25,058
  events/s (motion no-dedupe) and 3,921 events/s (dedupe); reader 1.5-1.6 ms.
- **Security/licence checks**: `scripts/license_check.py` OK (18 components,
  7 model notices including NanoDet); SBOM regenerated; `pip-audit --strict`
  reports no known vulnerabilities on the clean Python 3.12 environment.
- **8-camera synthetic soak re-run after the review fixes**
  (`tools/soak_test.py --cameras 8 --seconds 60 --fps 5 --width 640 --height
  360`): **pass** — 208 segments, 0.0 s max segment gap, 2,316 inference frames,
  27 startup window drops, 0 errors, ffmpeg_copy backend, steady-state RSS
  growth **-1.12%**, peak 151.1 MB. Still a short synthetic run, not a T1
  certification.
- **Docker note**: the local Docker Desktop daemon was unreachable on the
  final-review host (`Internal Server Error` on the named pipe / backend log
  `no connected NIC`), so no new local image build was run in this pass; the
  earlier 13.5 Docker 26.0.0 verification remains recorded above and CI now
  builds linux/amd64 + linux/arm64 images via buildx/QEMU.
- **Test suites** after fixes: legacy Python 3.9.23 **705 passed, 3 skipped**;
  clean Python 3.12 and 3.14 **693 passed, 15 skipped** each (paho-mqtt
  installed for the real MQTT socket integration test).

## Release 3.2.0 verification (25 December 2026)

Release checks on the released tree/artifacts:

- Test suites: legacy Python 3.9.23 **705 passed, 3 skipped**; clean Python
  3.12 and 3.14 **693 passed, 15 skipped** each.
- License check: **18 components, 7 model notices**; SBOM written;
  `pip-audit --strict`: **no known vulnerabilities**; JS syntax checks OK.
- ChokePoint and held-out re-validation: same numbers as the final-review
  block above (InsightFace 100% top-1 on P1E/P1L, 155/155 known held-out, 0/145
  unknown as known, 10 zero-drop streams at 5 FPS; dlib comparison reported).
- 8-camera 60 s synthetic soak: passed (208 segments, 0 gap, 0 errors, steady
  RSS -1.12%).
- Headless end-to-end smoke (Windows, clean Python 3.12 venv): `vigil setup`
  (face off, admin created, config/data co-located) → `vigil config set`
  (record enabled/continuous/1 s) → `vigil serve` → `/api/health` version
  `3.2.0` → login + all 12 web pages HTTP 200 → add local-video camera via API
  → recording segment indexed → `/api/clips/export` valid MP4 → backup
  create/list → diagnostics/metrics/audit/licenses. **PASS**.
- Windows artifacts: bundle 348.9 MB, portable zip 133.6 MB SHA256
  `3F0DA4546C2090770E8B6386092F499059674E329A83589BA3019886D85DA231`,
  installer 88.7 MB SHA256
  `E72644A3E6EA9060A69EB62AB335D0097E7B69881DD2931FEBF95D561C6D1DC8`;
  `scripts/release_check.ps1` passed all checks (unsigned, clean-VM click-through
  still manual).
- Docker: local daemon unavailable on this host during the release pass
  (named-pipe `Internal Server Error` / backend `no connected NIC`); CI
  buildx/QEMU workflow builds amd64+arm64. See competitive-plan §13.7.

## Release 3.3.0 verification (25 December 2026)

- **Tests:** full clean Python 3.12.10 environment (PySide6 6.12.1, PyAV
  19.1.0, onnxruntime 1.32.0 CPU, InsightFace 2.2, OpenCV 5.1.0.95,
  cryptography 51.0.1, pywin32 312, Playwright 1.66.1) -> **769 passed,
  8 skipped** (dlib absent so optional dlib tests skip cleanly). Includes
  browser E2E playback/export and the `/zones` canvas/rule browser test.
- **License/BOM/JS:** `scripts/license_check.py` -> **21 components / 7 model
  notices**; `dist/vigil.sbom.cdx.json` regenerated (CycloneDX 1.5); JS syntax
  checks pass for `app.js`, `models.js`, `settings.js` and `zones.js`.
- **Dependency audit:** `pip-audit --strict` on the full face-capable
  environment reports one advisory, **pillow 13.0.0 CVE-2026-137940**, with
  no fixed release available; Pillow is pulled only by the optional
  InsightFace/scikit-image chain. No other advisories were reported.
- **Windows artifacts:** `dist\Vigil` 584.4 MB (with PyAV/ONNX Runtime/
  InsightFace/pywin32 and 0 `.onnx`/`.dat`), `Vigil-portable-3.3.0.zip`
  252.8 MB SHA256
  `D9BD78BBF2C3E00C80B25ABF8BB430C43613365CB80BB90DBE6B6E98433A3250`,
  `Vigil-3.3.0-setup.exe` 177.6 MB SHA256
  `6ABD0EEBAFE5E0DBE19857EF09CEE356328ACAB70E77B168F3DA89195751A304`.
  `scripts/release_check.ps1` passed all checks; unsigned/clean-VM service
  boot remains manual.
- **External gates unchanged:** no T1-T4 1h/24h reference-hardware
  certification, physical multi-vendor ONVIF/PTZ/hardware decode matrix or
  validated liveness model was run. Local Docker daemon was unreachable
  (`Internal Server Error`), and a direct go2rtc fetch from this host hit an OS
  trust-store SSL error; CI workflows remain the build/provider verification
  path.

## Release 3.3.1 verification (25 December 2026)

- **Tests:** full env with CPU dlib 20.0.1 installed -> **786 passed,
  4 skipped** (1 no-CUDA HOG probe + 3 POSIX mode tests). New tests cover the
  desktop first-run dialog, masked password prompt, gallery cards, frozen/CLI
  setup, WebSocket restream tunnel, real go2rtc archive member extraction,
  Pillow exclusion and tomlkit 0.12 config clearing.
- **Min-deps/tomlkit 0.12:** rules UI + media-stack tests pass with
  tomlkit 0.12.0; empty rule deletion no longer hits `'Null' object has no
  attribute '_trivia'` and cleared optional fields do not persist stale.
- **Browser without Qt:** `pytest -m browser --collect-only` succeeds when
  PySide6 is unavailable (tests/gui ignored cleanly).
- **Frozen GUI:** `Vigil.exe` with an isolated setup config served
  `/api/health` `{"ok":true,"version":"3.3.1"}` and `/login` 200; `doctor`
  reports `dlib_hog` available with recognition disabled until models are
  fetched; `release_check.ps1` passed every check including **no bundled
  Pillow** (artifact excludes `PIL`).
- **go2rtc/WebRTC:** real go2rtc v1.11.0 ran with a generated config; Vigil's
  authenticated `/restream/front/stream.html` returned 200 and the relative
  WebSocket signaling URL; `/restream/front/api/ws?src=front` returned
  `101 Switching Protocols` and relayed a JSON signaling response. Fetch
  script extraction fixed for `go2rtc_windows_amd64.exe` and verified against
  the pinned archive hash.
- **Artifacts:** bundle 578.2 MB (CPU dlib, no PIL, 0 weights), portable
  247.9 MB SHA256
  `C2CAB7A433330FFD6EC5DDC3A3E17D8F0C5D6F9CA005E5D9C21DAFB45BADACDA`,
  installer 174.9 MB SHA256
  `EE5DBEA00A4F1FF2F3699012EEE41AE04B1AF6511EA7CCAECF01CD68828410CF`.
  License check 22 components / 7 model notices; SBOM regenerated. Full
  developer env `pip-audit` still reports Pillow 13.0.0 CVE-2026-137940 only
  (optional InsightFace chain; not present in bundle).

## Release 3.3.2 verification (26 December 2026)

- **Tests:** full environment `pytest -q` -> **789 passed, 4 skipped** (1
  no-CUDA HOG probe + 3 POSIX mode tests); browser suite **3 passed**. New
  coverage includes theme contrast/token checks, brand asset/IP icon wiring,
  README image resolution, emblem/wordmark web assets, People/Zones/Models
  visual review and the refreshed demo-data screenshot flow.
- **Static/artifacts:** license check **22 components / 7 model notices**;
  SBOM regenerated (CycloneDX 1.5); JS syntax checks pass; frozen GUI served
  `/api/health` `{"ok":true,"version":"3.3.2"}` and `/login` 200;
  `release_check.ps1` passed all checks.
- **Windows artifacts:** bundle 580.3 MB (CPU dlib, no PIL, 0 weights),
  portable 250.1 MB SHA256
  `E7B086A3834C381F49EFF3F014D0791C2BC68C00052766FD1E97C161709E6044`,
  installer 177.2 MB SHA256
  `44D1F94EAD66A199F881CFC3B4D583C71B47F1CA5224BC67389A358CA25AA09E`.
  README screenshots regenerated from the real desktop/web demo pipeline using
  `data/live-videos/` with Unknown/Resident overlays; docs screenshots and
  release notes synced.
- **Dependency audit:** full developer environment `pip-audit` still reports
  Pillow 13.0.0 CVE-2026-137940 only (optional InsightFace/scikit-image
  chain; not present in bundle). No new advisories.

## Scale target status (honest)

| Tier | Cameras | Status |
|---|---|---|
| T1 | 8 | 2-minute synthetic 8-camera record+analysis soak passed (0 errors, 0 gap, steady RSS -0.14%); 1-hour 4MP 15 FPS face-recognition run on reference hardware is still a gate. |
| T2 | 32 | Short 32-camera record-only synthetic smoke passed; 1-hour GPU/hardware-decode/face-analysis and write-error certification not run. |
| T3 | 64 | Short 64-camera record-only synthetic smoke passed; 24-hour soak not run. |
| T4 | 128 | Short 128-camera record-only synthetic smoke passed; 24-hour soak and 16-live-tile responsiveness certification not run. |

The repository intentionally does not claim T3/T4 until a published soak
report with hardware, exact commands, raw JSON and gap analysis exists.
`tools/soak_test.py` and the `Scale Soak` GitHub workflow provide the 24-hour
run path (self-hosted/manual for full 24h). Provider support status is produced
by `tools/provider_smoke.py`; providers reported `not_available` are not
promised. FFmpeg decode supports explicit `hardware.decode` modes
(`auto`/`none`/`nvdec`/`qsv`/`vaapi`/`d3d11va`/`videotoolbox`) with stderr
decoder evidence and honest fallback; OpenCV capture can also pass
`CAP_PROP_HW_ACCELERATION` per camera with fallback/status; `ffmpeg -hwaccels`
is reported in Diagnostics.
