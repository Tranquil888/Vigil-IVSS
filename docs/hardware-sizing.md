# Camera storage and hardware sizing

## Storage formula

Vigil uses decimal GB for sizing examples:
`GB = cameras * bitrate_mbps / 8 * 86400 * days / 1000`.

Examples (video only, decimal GB):

| Cameras | Bitrate | Days | Storage |
|---:|---:|---:|---:|
| 1 | 2 Mbps | 30 | 648 GB |
| 4 | 2 Mbps | 30 | 2,592 GB (2.6 TB) |
| 8 | 4 Mbps | 30 | 10,368 GB (10.4 TB) |
| 16 | 4 Mbps | 14 | 9,677 GB (9.7 TB) |
| 32 | 2 Mbps | 7 | 4,838 GB (4.8 TB) |

Note: an earlier draft of `docs/competitive-plan.md` quoted ~650 GB for 4
cameras; that figure is for one camera (648 GB decimal). The current plan and
the calculator above are authoritative; verify against measured segment sizes.

Use `tools/disk_calculator.py` or `vigil sizing --cameras 4 --bitrate-mbps 2
--days 30 --json`, or `GET /api/sizing?cameras=4&bitrate_mbps=2&days=30`.
Add 5-15% overhead for filesystem/segment slack and extra if audio is enabled.
Set `record.max_size_gb` and `record.min_free_gb` to enforce quotas and
emergency oldest deletion.

## Hardware guidance (starting points, validate with benchmarks)

- **CPU only:** motion and face analysis are CPU-heavy; keep `analysis_fps`
  low (2-5), use sub-streams, disable object detection or use a small ONNX
  model. `onnxruntime` CPU provider is the baseline.
- **Intel iGPU/Arc:** ONNX Runtime OpenVINO provider is the target; verify
  with `tools/provider_smoke.py`. Recording stream copy avoids decode cost.
- **NVIDIA RTX 3050 8 GB reference:** measured 12-14 streams at 5 FPS with one
  face using InsightFace `buffalo_s`; see [benchmarks.md](benchmarks.md).
  Install matching CUDA/cuDNN runtime yourself; no NVIDIA DLLs are bundled by
  default.
- **ARM64 Linux:** CPU baseline for Docker; performance must be measured on
  the target board. Optional accelerators depend on ONNX Runtime provider
  availability.
- **Recording scale:** stream-copy recording is I/O and network bound. Use
  local SSD/NVMe or a 1 Gbit+ link; a slow disk should surface as dropped/
  missing segments and `recordings` errors, not capture/display latency.

Do not publish T3/T4 claims without a 24-hour soak report; run
`tools/soak_test.py --cameras N --seconds 86400 --output soak.json` on the
reference machine.
