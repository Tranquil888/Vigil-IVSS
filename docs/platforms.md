# Platform support matrix

| Platform | Status | Install path | Notes |
|---|---|---|---|
| Windows 10/11 x64 | Primary desktop/server | `scripts/setup_env.ps1`, PyInstaller/Inno Setup | Qt desktop optional; headless `vigil serve` works. |
| Linux x86_64 (Ubuntu 22.04/24.04/26.04, Debian 12/13) | Primary server | `deploy/install_linux.sh`, Docker | No Qt requirement; systemd unit or container. |
| Linux arm64 (Ubuntu/Debian) | Supported server | Docker, pip/venv | CPU analysis performance must be verified per device; optional accelerators documented. CI builds arm64 Docker and runs native headless tests. |
| macOS 13+ Apple Silicon | Experimental / community | pip/venv, launchd | CoreML/VideoToolbox are optional provider targets; no parity claim without CI hardware. |
| macOS Intel | Best effort | pip/venv | Not a release gate. |

## UI and CLI parity notes (v3.3.2)

- The Qt desktop console now uses the Frigate-style shell (slim icon rail, top
  bar with **Open Web UI**, rounded cards, Events snapshot gallery and metric
  pills), neutral graphite surfaces, off-white primary buttons, bright
  grid/tile hairlines and the Vigil emblem/wordmark; it has a first-run setup
  wizard. It covers live/events/people/cameras/diagnostics and the original
  eight Settings sections. Config schema v2
  sections (`api`, `auth`, `record`, `hardware`, `detection`, `notifications`,
  profiles, schedules, rules, licensing/compliance pages) are edited in the
  local web UI or `config.toml`/`vigil config`, not all in the Qt Settings form.
- The first-run wizard starts the local web UI (`http://127.0.0.1:8080`) and
  enables continuous recording by default; the installer adds a Start-menu
  **Vigil (Web UI + Desktop)** shortcut (`Vigil.exe --web`).
- The Windows 3.3.2 release bundle includes CPU dlib 20.0.1 and PyAV/ONNX
  Runtime/InsightFace/pywin32 packages, the new Vigil executable/installer
  icon and web emblem/wordmark assets, excludes Pillow, and bundles no model
  weights.
- The headless web UI and CLI share `AppContext`, SQLite, vault and the same
  validation/service layer as the desktop app. ONVIF discovery/profile/PTZ,
  backup download and restore, clip export with redaction toggle, DSR deletion,
  unknown-cluster review, user/role and API-key management are available in
  the web UI/API/CLI. Full TOML diff/migrate/export/import remains CLI-first
  (`vigil config ...`), and the Qt Settings form still edits the legacy eight
  sections only.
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
- **Video decode:** per-camera `hardware.decode` selection
  (`auto/none/nvdec/qsv/vaapi/d3d11va/videotoolbox`) is passed to OpenCV
  capture open parameters and reported honestly with requested/actual mode and
  fallback reason in Diagnostics and `/api/diagnostics`; `ffmpeg -hwaccels` is
  reported by doctor. Availability depends on the OpenCV build and platform
  backend, so verify the reported actual mode on each host. Recording stream
  copy bypasses decode entirely.
- **Hardware sizing:** see [benchmarks.md](benchmarks.md) for measured
  reference hardware and [performance-review.md](performance-review.md) for
  current single-server measurements. Do not claim T3/T4 soak results until a
  24-hour run has been published.

## macOS experimental launchd (community)

`deploy/install_macos.sh` creates a venv and prints the `vigil setup`/`serve`
commands. To run it as a user LaunchAgent after completing setup, create
`~/Library/LaunchAgents/com.vigil.server.plist` (replace the paths/venv with
your checkout) and load it with `launchctl`:

```xml
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN"
  "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>com.vigil.server</string>
  <key>ProgramArguments</key><array>
    <string>/path/to/vigil/.venv/bin/vigil</string>
    <string>serve</string>
    <string>--config</string>
    <string>/Users/YOU/Library/Application Support/Vigil/config.toml</string>
    <string>--data-dir</string>
    <string>/Users/YOU/Library/Application Support/Vigil</string>
  </array>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>StandardOutPath</key><string>/tmp/vigil.out.log</string>
  <key>StandardErrorPath</key><string>/tmp/vigil.err.log</string>
</dict></plist>
```

```sh
launchctl load ~/Library/LaunchAgents/com.vigil.server.plist
launchctl list | grep com.vigil.server
```

This path is experimental and not covered by CI hardware tests; verify
CoreML/VideoToolbox and camera behavior on your Mac before relying on it.

## Optional model providers

Model weights are never in the repository or release artifacts. Install them
explicitly with `scripts/fetch_models.py`, `scripts/fetch_insightface.py` or
`vigil models ...` after reviewing the license notices. The dlib path prefers
`shape_predictor_5_face_landmarks.dat` (CC0) and accepts a pre-existing legacy
68-point file for backwards compatibility.
