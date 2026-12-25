# Benchmarks and scale validation

Measurements are engineering data for the exact hardware, OS, dependency
versions and commands recorded with each run. Do not treat these numbers as
T1-T4 certification unless a 24-hour soak run is included.

## Current baseline (Vigil 3.0 implementation milestone)

The existing performance review records the following local measurements on
2026-12-23/24 (see [performance-review.md](performance-review.md) for full
methodology):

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

```powershell
# Unit/perf harness
.\dlib-env\Scripts\python.exe -m pytest -q
.\dlib-env\Scripts\python.exe tools\core_benchmark.py

# Synthetic recording + analysis benchmark (small smoke; tune size/cameras)
.\dlib-env\Scripts\python.exe tools\scale_benchmark.py --cameras 2 --seconds 5 --json

# Bounded soak report
.\dlib-env\Scripts\python.exe tools\soak_test.py --cameras 2 --seconds 60 --output soak.json

# Provider availability and optional tiny ONNX smoke
.\dlib-env\Scripts\python.exe tools\provider_smoke.py --json --models-dir models

# Storage sizing example (4 cameras, 2 Mbps, 30 days = 2,592 GB decimal)
.\dlib-env\Scripts\python.exe tools\disk_calculator.py --cameras 4 --bitrate-mbps 2 --days 30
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
- **Full test suites**: legacy Python 3.9.23 environment **701 passed, 3
  skipped** (POSIX-only permission tests); clean Python 3.12.10 venv **689
  passed, 15 skipped**; clean Python 3.14.0 venv **689 passed, 15 skipped**
  (optional dlib/InsightFace model tests skip when those packages/models are
  absent). Suites include offscreen GUI/e2e tests and real localhost MQTT/SMTP
  socket tests; JS syntax was checked with Node.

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
promised. Hardware decode uses OpenCV `CAP_PROP_HW_ACCELERATION` per camera
with honest fallback/status (`hardware.decode` auto/none/nvdec/qsv/vaapi/
d3d11va/videotoolbox); `ffmpeg -hwaccels` is reported in Diagnostics.
