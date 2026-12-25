# Platform support matrix

| Platform | Status | Install path | Notes |
|---|---|---|---|
| Windows 10/11 x64 | Primary desktop/server | `scripts/setup_env.ps1`, PyInstaller/Inno Setup | Qt desktop optional; headless `vigil serve` works. |
| Linux x86_64 (Ubuntu 22.04/24.04/26.04, Debian 12/13) | Primary server | `deploy/install_linux.sh`, Docker | No Qt requirement; systemd unit or container. |
| Linux arm64 (Ubuntu/Debian) | Supported server | Docker, pip/venv | CPU analysis performance must be verified per device; optional accelerators documented. |
| macOS 13+ Apple Silicon | Experimental / community | pip/venv, launchd | CoreML/VideoToolbox are optional provider targets; no parity claim without CI hardware. |
| macOS Intel | Best effort | pip/venv | Not a release gate. |

## UI and CLI parity notes (v3.0)

- The Qt desktop console covers live/events/people/cameras/roles/diagnostics and
  the original eight Settings sections. Config schema v2 sections (`api`,
  `auth`, `record`, `hardware`, `detection`, `notifications`, profiles,
  schedules, rules, licensing/compliance pages) are edited in the local web UI
  or `config.toml`/`vigil config`, not all in the Qt Settings form.
- The headless web UI and CLI share `AppContext`, SQLite, vault and the same
  validation/service layer as the desktop app. ONVIF endpoints, backup download,
  clip export/redaction, DSR deletion and unknown-cluster review are available
  in the web UI/API/CLI; some advanced operations (redaction toggle, full TOML
  diff, API keys) are API/CLI-first by design.
- Recording, notifications, ONVIF and object detection work without Qt; a
  missing optional dependency/model reports its status in Diagnostics and
  `vigil doctor --json` on every platform.

## Hardware support policy

- **Inference:** CPU baseline; NVIDIA CUDA primary GPU path; Intel OpenVINO,
  DirectML/Windows ML, CoreML and ROCm are opt-in provider targets verified by
  `tools/provider_smoke.py` once available in the installed ONNX Runtime.
  Provider selection must report the provider actually used and any fallback.
  Verified locally: CPU and CUDA ONNX Runtime, OpenVINO (with `openvino`
  package native libs auto-discovered), and DirectML on Windows. Face backend
  `inference.device` accepts `auto`, `cpu`, `cuda`, `cuda:N`, `openvino`,
  `directml`/`dml`, `coreml`, `rocm` and `xnnpack`; unavailable providers fall
  back to CPU with an explicit note. CoreML is macOS-only and ROCm is
  Linux/AMD-only so they remain unverified on this Windows/NVIDIA host.
- **Video decode:** auto-detect NVDEC, Intel QSV/VAAPI, AMD VAAPI, D3D11VA and
  VideoToolbox where available; per-camera override; software fallback. The
  actual decoder/backend is exposed in Diagnostics and `/api/diagnostics`.
  Recording stream copy bypasses decode entirely.
- **Hardware sizing:** see [benchmarks.md](benchmarks.md) for measured
  reference hardware and [performance-review.md](performance-review.md) for
  current single-server measurements. Do not claim T3/T4 soak results until a
  24-hour run has been published.

## Optional model providers

Model weights are never in the repository or release artifacts. Install them
explicitly with `scripts/fetch_models.py`, `scripts/fetch_insightface.py` or
`vigil models ...` after reviewing the license notices. The dlib path prefers
`shape_predictor_5_face_landmarks.dat` (CC0) and accepts a pre-existing legacy
68-point file for backwards compatibility.
