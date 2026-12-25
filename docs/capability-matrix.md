# Capability matrix (Vigil 3.3.0)

This matrix records what ships and what is verified in Vigil 3.3.0. It is not
a marketing claim: entries marked **partial** or **unverified** remain known
gaps; see [docs/releases/3.3.0.md](releases/3.3.0.md) and the
[3.4.0](releases/3.4.0.md), [3.5.0](releases/3.5.0.md) and
[3.6.0](releases/3.6.0.md) roadmap slices (all delivered in 3.3.0, not separate
releases).

| Install path | Recording / media | Models | Web UI / auth | Remote live | Services / packaging |
|---|---|---|---|---|---|
| Windows frozen bundle (`dist/Vigil`) | PyAV collected in the release build (stream-copy recording without system `ffmpeg.exe`); motion/event copy gating; OpenCV fallback warns loudly | Web Models page + license gate, hash/size verification; Python `insightface`/`onnxruntime` collected, weights never bundled | Responsive sidebar web UI, camera/person/user edits, settings tabs, notifications CRUD, TOTP login, `/zones` canvas editor | Authenticated same-origin `/restream/<id>/...` proxy to loopback go2rtc; MJPEG fallback | PyAV/ONNX/InsightFace packages, `vigil-cli.exe` console companion, optional `pywin32` service task in Inno Setup when built with `winservice` |
| Windows source (`setup_env.ps1`) | Installs PyAV/ONNX/MQTT extras; explicit `record.ffmpeg_bin` / `VIGIL_FFMPEG` / PATH FFmpeg | Models page and `vigil models list/verify/fetch/remove` | Same web UI; Qt desktop remains supported | Same proxy + MJPEG | `vigil service install/start/stop/status` (pywin32 optional) |
| Docker (`Dockerfile`, `docker-compose.yml`) | Debian `ffmpeg` installed by default; default extras `[record,onnx,mqtt]`; stream-copy H.264 | Web/CLI model fetch; no weights in image | Same UI/API inside container | Proxy inside container; WebRTC media port/UDP reachability still required or use MJPEG | Non-root `vigil` user; healthcheck unchanged |
| Linux native installer (`deploy/install_linux.sh`) | Installs `ffmpeg` package + `.[record,onnx,mqtt]` in service venv | InsightFace opt-in remains license-gated | Same UI/API; systemd hardening unchanged | Same proxy; MJPEG fallback | Root-owned `/opt/vigil`, `vigil` service user, systemd |
| macOS (experimental) | Source only; FFmpeg/PyAV as installed by user | `insightface` extra optional | Same web UI | MJPEG fallback; sidecar unverified | No packaged installer; CoreML/VideoToolbox unverified |

## Feature detail

- **Recording:** independent camera workers; FFmpeg/PyAV stream copy first;
  motion/event modes keep stream copy and gate cache segments with
  pre/post-capture windows; OpenCV re-encode remains an explicit fallback and
  Diagnostics/doctor report `opencv_reencode` with an `mp4v` browser warning.
- **Media stack detection:** `record.ffmpeg_bin` literal config path →
  `VIGIL_FFMPEG` → frozen bundle `ffmpeg` → `PATH`; Diagnostics/doctor `media`
  block reports path/source/version, PyAV availability and per-camera backend.
- **Models:** distributed registry includes dlib, NanoDet-Plus and pinned
  InsightFace archives. Every download requires explicit license acceptance,
  HTTPS-only transport, SHA256/size verification; no `*.onnx`/`*.dat` weights
  are bundled.
- **UI:** sidebar/topbar layout styled after Frigate's density using Vigil's
  existing palette (no new theme colors); Events gallery cards, Live tiles,
  playback timeline/export, camera/people/user edit forms, notification
  channels with test-send, Settings Essentials and Advanced TOML tabs, Models
  page. CSP remains `style-src 'self'`; inline style attributes are avoided.
- **Security:** TOTP/2FA (RFC 6238, ±1 step window, replay prevention,
  single-use recovery codes, encrypted secret at rest via vault/Fernet),
  schema v7 with private pre-migration backup; `api.allowed_hosts` DNS
  rebinding hardening for non-loopback listeners; authenticated loopback
  restream proxy strips cookies/hop headers and checks same-origin; secrets
  remain masked and stale masked values never accepted after destination
  changes.
- **Inference breadth:** FFmpeg rawvideo decode source with explicit hardware
  mode arguments, stderr decoder evidence and honest OpenCV fallback;
  `tools/decode_probe.py`; ONNX Runtime provider synthetic probe
  (`tools/provider_smoke.py --synthetic`); object tracker assigns stable
  class-aware track IDs and dedupes events per track.
- **ONVIF:** WS-Discovery dedupe + interface bind, Digest (default) or
  WS-Security UsernameToken (`auth_mode="wsse"`, PasswordText or PasswordDigest)
  SOAP calls; fixtures and virtual HTTP devices pass.

## Remaining verified gaps / non-claims

- No independently published T1–T4 1-hour/24-hour 4MP reference-hardware
  certification run is included here; `tools/rtsp_farm.py` and
  `tools/soak_test.py --tier` exist to run them, and short runs must not be
  presented as certification.
- No physical two-vendor ONVIF/PTZ certification in this environment; only
  fixtures/virtual devices.
- No validated passive liveness/anti-spoofing model: `validated: false`, and
  optical spoofing remains possible.
- Restream WebSocket upgrade is reported as unsupported by the stdlib HTTP
  proxy (501) rather than faked; MJPEG works through Vigil, and a direct
  HTTPS reverse proxy to go2rtc is required if WebRTC/MSE signaling is needed.
- Zone/rule editing is implemented on `/zones` (canvas polygon/line drawing,
  normalized zone save with geometry validation, rules CRUD with live reload,
  and a canvas/line browser E2E test). Advanced profiles/schedules still use
  TOML.
- Windows installer is unsigned and a clean-VM service boot run was not
  possible on this machine; the service task is opt-in and requires the
  `winservice` extra.
- Dlib was not installed in the local verification venv; face CDC tests skip
  cleanly. InsightFace/ONNX Runtime CPU and local Chrome Playwright paths were
  exercised. The face-capable full environment's `pip-audit` reports
  `pillow 13.0.0` / `CVE-2026-137940` with no fixed release available (pulled
  only by the optional InsightFace/scikit-image chain); no other advisories
  were reported.
