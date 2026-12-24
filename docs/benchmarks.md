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

## Scale target status (honest)

| Tier | Cameras | Status |
|---|---|---|
| T1 | 8 | Not yet certified in this workspace; run `scale_benchmark.py` on reference hardware and publish raw JSON. |
| T2 | 32 | Requires GPU/accelerated decode and stream-copy recording; benchmark infrastructure is in place; no certified result claimed. |
| T3 | 64 | 24-hour soak required; not claimed. |
| T4 | 128 | 24-hour soak required; not claimed. |

The repository intentionally does not claim T3/T4 until a published soak
report with hardware, exact commands, raw JSON and gap analysis exists.
Provider support status is produced by `tools/provider_smoke.py`; providers
reported `not_available` are not promised.
