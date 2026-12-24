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

## Completion verification (25 December 2026)

Measured locally on Windows, Python 3.9 test environment (source compatible
with 3.12+), 16 logical CPUs, ONNX Runtime GPU 1.19.2:

- Provider smoke (`tools/provider_smoke.py --onnx-model <nanodet.onnx>`):
  available providers `TensorrtExecutionProvider`, `CUDAExecutionProvider`,
  `CPUExecutionProvider`; CPU and CUDA tiny inference both **ok**; OpenVINO,
  DirectML, CoreML, ROCm and XNNPACK reported **not_available** in this
  environment (not claimed). dlib probe reports CUDA/cuDNN available.
- Real NanoDet NanoDet-Plus 1.5x 416 ONNX (SHA256 verified, 3,800,954 bytes):
  loaded on `CUDAExecutionProvider` with 6 outputs (3 class maps + 3 box maps)
  and decoded correctly; on a 810x1080 street image it found 5 objects
  (person 0.775, bus 0.642, three more persons 0.37–0.49) at **10.2 ms p50 /
  10.8 ms p95** per 416x416 detect after warmup; blank image 0 false
  detections. Earlier random 640x480 probe: 33.1 ms p50 / 47.9 ms p95. The
  downloaded test image and model were temporary and are not bundled.
- 8-camera synthetic `scale_benchmark.py --cameras 8 --seconds 8 --fps 5
  --width 640 --height 360 --mode record+analysis`: 0 errors, 296 inference
  frames, 16 queue drops during the startup window, 88 recording segments,
  0.0 s max segment gap, ~1.9% CPU, 151 MB RSS. This is a smoke measurement,
  **not** a 1-hour/T1 certification.
- Actual go2rtc Windows binary (downloaded outside the repository) started
  through `Go2RtcManager` on loopback, parsed the generated Windows-path
  camera config, served `/api/streams` on `127.0.0.1:1984`, and stopped cleanly
  with config removal; MJPEG fallback remains available when the binary is
  absent (including Docker default).
- Docker CLI 26.0.0 is installed but the local Docker daemon/service could not
  be started without administrator rights, so the image build/healthcheck was
  not executed in this environment. CI has a `docker-build` job for real
  runners.
- Two virtual ONVIF HTTP devices with Basic auth, profiles, stream URI and PTZ
  were exercised over real localhost HTTP (`tests/test_competitive_completion.py`).

## Scale target status (honest)

| Tier | Cameras | Status |
|---|---|---|
| T1 | 8 | Synthetic 8-camera smoke passed (0 errors/gaps); 1-hour 4MP continuous-record certification and reference iGPU/RTX hardware run still require a real runner. |
| T2 | 32 | Requires GPU/accelerated decode and stream-copy recording; benchmark infrastructure is in place; no certified result claimed. |
| T3 | 64 | 24-hour soak required; documented gap. |
| T4 | 128 | 24-hour soak required; documented gap. |

The repository intentionally does not claim T3/T4 until a published soak
report with hardware, exact commands, raw JSON and gap analysis exists.
`tools/soak_test.py` and the `Scale Soak` GitHub workflow provide the 24-hour
run path (self-hosted/manual for full 24h). Provider support status is produced
by `tools/provider_smoke.py`; providers reported `not_available` are not
promised. Hardware decode uses OpenCV `CAP_PROP_HW_ACCELERATION` per camera
with honest fallback/status (`hardware.decode` auto/none/nvdec/qsv/vaapi/
d3d11va/videotoolbox); `ffmpeg -hwaccels` is reported in Diagnostics.
