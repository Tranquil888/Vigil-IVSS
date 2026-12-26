# Real-world usage: setup to exploitation (Vigil 3.3.2)

This guide is intentionally practical and honest. It walks a new operator from
install/setup through configuration, camera onboarding, recording/playback,
alerts, users, backup and daily operations, then maps realistic market segments
to what Vigil actually does well — and where it does not fit without more
engineering or external verification.

Vigil is a **local-first, single-server, privacy-focused NVR/face-recognition
appliance** aimed at roughly 1–16 cameras, with a recording-only path that has
been smoke-tested to 128 synthetic streams. It is not an enterprise VMS, not a
cloud service, and not yet hardware-certified at 64–128 camera T3/T4 scale.
See "Honest market fit" below before promising a deployment.

## 1. Choose a deployment path

| Path | Best for | Status / caveats |
|---|---|---|
| Windows desktop app (`vigil-gui`/bundle) | 1-8 camera home lab, small office; first-run setup + Settings GUI | Primary Windows path. Launch `Vigil.exe` (installer or portable) and complete the first-run wizard; no CLI step. The Frigate-style desktop shell has **Open Web UI** and the installer adds a `Vigil (Web UI + Desktop)` Start-menu shortcut. Qt Settings edits the legacy 8 sections; schema-v2 sections are web/TOML. The 3.3.2 bundle includes PyAV/ONNX Runtime/InsightFace packages and CPU dlib, excludes Pillow, bundles no weights, and carries the new Vigil emblem/wordmark and app icons; unsigned installer may trigger SmartScreen. |
| Windows headless (`vigil serve`) | Mini-PC/server with browser-only operation | Same `AppContext`; no Qt needed. Install Python 3.12-3.14 with `.[record,onnx,mqtt]` plus optional `.[winservice]`; `vigil service install` (or the installer's opt-in service task) registers the Windows service. `vigil-cli setup` now shows `*` while typing the admin password. |
| Linux native systemd installer | Ubuntu 24.04/26.04, Debian 13 x86_64; Ubuntu/Debian arm64 | `deploy/install_linux.sh` installs distro FFmpeg, builds dlib, installs `.[record,onnx,mqtt]` (InsightFace opt-in) and downloads models. Needs Python 3.12+; Ubuntu 22.04/Debian 12 use Docker or user-installed Python 3.12+. |
| Docker / Compose | Headless server, reproducible deployment, amd64 CI-verified; arm64 CI build | Non-root `uid=10001`, loopback port by default, `/config` `/data` `/media`, healthcheck. Local Docker verification was recorded in 3.1.0; the final 3.2.0 host had an unreachable Docker daemon, so treat local Docker as externally gated. |
| macOS 13+ Apple Silicon (experimental) | Community/personal | pip/venv + launchd instructions in `docs/platforms.md`; CoreML/VideoToolbox untested in CI, no parity claim. |

### 1.1 Windows desktop / first run

**Release installer/portable (ordinary user):** run `Vigil-3.3.2-setup.exe`
(or extract the `Vigil-portable-3.3.2.zip` portable zip and run `Vigil\Vigil.exe`). On first launch the
**Welcome to Vigil** dialog asks for the admin password, starts the local Web
UI, enables continuous recording for cameras added later, and leaves face
recognition off unless you explicitly tick it. Use **Open Web UI** in the
desktop top bar (or the Start-menu **Vigil (Web UI + Desktop)** shortcut) to
open `http://127.0.0.1:8080`; the desktop app keeps the server running, even
when minimized to the tray.

**From source:**

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[gui,dev,record,onnx,mqtt]"
.\scripts\fetch_models.py --dest "$env:LOCALAPPDATA\Vigil\models"
.\.venv\Scripts\python.exe -m vigil.app
```

The source desktop app also shows the first-run wizard; `vigil setup` remains
available for CLI/headless setups and shows `*` while you type the password
(or use `--password`/`--non-interactive`). Start `vigil.app` for the Qt
console, or `vigil serve` to use only the browser UI at
`http://127.0.0.1:8080`.

### 1.2 Headless Linux with systemd (Ubuntu 24.04/26.04, Debian 13)

```sh
sudo ./deploy/install_linux.sh
sudo nano /etc/vigil/config.toml
sudo -u vigil /opt/vigil/.venv/bin/vigil config validate --config /etc/vigil/config.toml
sudo systemctl enable --now vigil
curl -s http://127.0.0.1:8080/api/health
```

The installed `/etc/vigil/config.toml` comes from `config.example.toml`: the
web UI is enabled on loopback and `[face] detector = "none"` until you opt in.
Create the first administrator either with `vigil setup --config
/etc/vigil/config.toml --data-dir /var/lib/vigil` (run as the `vigil` user) or
open `/setup` from the loopback host (or with `api.setup_token` from a remote
machine). Reload with `sudo systemctl reload vigil`.

Optional InsightFace opt-in:

```sh
sudo ./deploy/install_linux.sh --insightface --accept-insightface-license --insightface-pack buffalo_sc
```

InsightFace pretrained weights are **non-commercial research only**; see
`docs/insightface.md` and `docs/compliance/README.md`.

### 1.3 Docker / Compose

```powershell
docker compose up --build -d
# either run the interactive setup in the container:
docker compose run --rm vigil vigil setup --config /config/config.toml
# or set a one-time setup token before opening the UI:
$env:VIGIL_SETUP_TOKEN = "long-random-token"; docker compose up -d
```

Open `http://127.0.0.1:8080`. Volumes default to `./config`, `./data`,
`./media`; change `docker-compose.yml` to persistent paths before production.
Put a TLS reverse proxy in front before LAN exposure and set
`VIGIL__API__SETUP_TOKEN` for remote first-run setup.

## 2. From setup to a working surveillance flow

1. **First admin / setup.** `vigil setup` or `/setup` creates one
   `admin` account and optionally enables face biometrics. Face recognition is
   off by default for new installs; enabling it asserts you have a lawful basis
   and notices.
2. **Models (optional).**
   - dlib: `scripts/fetch_models.py --dest <models dir>` (CC0 5-point preferred
     model; legacy 68-point is accepted if already present).
   - InsightFace: `scripts/fetch_insightface.py --dest <models dir> --pack
     buffalo_s --accept-license` (non-commercial terms).
   - Object detection: `vigil models fetch nanodet_plus_m_1_5x_416
     --accept-license` (Apache-2.0 OpenCV Zoo model, user-fetched; COCO terms
     still need review for commercial use).
   - Liveness: hook exists but **no model weights are bundled or validated**;
     leave off unless you supply and validate your own.
3. **Add a camera.** Web **Cameras** page: add an RTSP/ONVIF/HTTP/file/webcam
   source; use **Discover** for WS-Discovery and profile lookup/PTZ on ONVIF
   devices; test the stream before saving. Store credentials with
   `vigil secrets set <camera-id> --stdin` (or the web config flow) and use
   `source = "vault"`. `{stream}` is replaced by `analysis_stream`/`main`/`sub`.
4. **Configure recording and storage.** In `[record]` set `enabled = true`,
   `mode = "continuous"` (stream copy, lowest CPU), or `"motion"`/`"event"`
   (stream-copy segments gated by pre/post-capture windows; only if neither
   FFmpeg nor PyAV is available does it fall back to the CPU-heavy OpenCV
   re-encode with `mp4v`, which Diagnostics warns about),
   retention days, `max_size_gb`, `min_free_gb`, and `pre_capture_s`/
   `post_capture_s` for event clips. Size the disk first with
   `vigil sizing --cameras N --bitrate-mbps M --days D` or the web sizing API.
5. **Verify live, playback and traces.** Open **Live**, confirm tiles update
   and no dropped-frame/error warnings appear in **Diagnostics**. Open
   **Playback**, scrub the timeline/blocks/event markers, play a range and
   export a clip with optional redaction. Open **Events** to filter/export CSV
   or delete by camera/person/before.
6. **Recognize people (optional).** Add people with photos on the **People**
   page (or `vigil people add NAME --photo ...`), review per-person thresholds
   and calibration report (`vigil people calibration --json`), review/merge/
   promote unknown clusters, and rebuild embeddings after model changes.
   For new galleries, treat defaults as starting points and recalibrate.
7. **Alerts.** Configure `[[notifications.channels]]` for SMTP, webhook (with
   optional HMAC), MQTT (optional `paho-mqtt`; Home Assistant discovery),
   ntfy or Telegram, with routing filters, cooldowns and quiet hours. Check the
   **Notifications** page/delivery log for real attempt/status/error evidence.
8. **Users and audit.** Create `operator` and `viewer` accounts, use API keys
   with narrow scopes for automation, review **Audit**, and keep the last
   enabled admin. TOTP/2FA (authenticator code plus single-use recovery codes)
   is available per user; also use strong unique passwords and loopback/TLS
   exposure, and configure `api.allowed_hosts` for non-loopback reverse-proxy
   hostnames.
9. **Backups and upgrade safety.** Enable `[backup] enabled = true` or run
   `vigil backup create`; verify with `vigil backup verify`; restore with
   `vigil backup restore` (staged and applied at next startup with a
   pre-restore safety backup). Schema upgrades create a private pre-migration
   backup automatically. Never restore over a live running database.
10. **Health and metrics.** `vigil doctor --json`, web **Diagnostics**,
    `GET /api/diagnostics`, `GET /api/metrics` (Prometheus text), logs under
    `<data_dir>/logs/vigil.log`. Check disk free, recording backend mode,
    camera online/offline, provider actually used and config warnings before
    calling a deployment healthy.

## 3. Configuration, security and operations checklist

- **Config location:** `%APPDATA%\Vigil\config.toml` (Windows) or
  `/etc/vigil/config.toml` (systemd); data in `%LOCALAPPDATA%\Vigil` or
  `/var/lib/vigil`. Override with `VIGIL_CONFIG`, `VIGIL_DATA_DIR`,
  `--config`, `--data-dir`.
- **Schema v2:** includes, `VIGIL__SECTION__KEY` env overrides, profiles,
  schedules, per-camera overrides, rules. Validate before reload:
  `vigil config validate --config ...`; inspect/diff with `vigil config
  get/diff/export`.
- **Secrets:** camera URLs and sensitive channel fields live in the platform
  vault (DPAPI on Windows, Fernet on POSIX). Do not paste passwords into TOML
  or process arguments; use `vigil secrets`/web UI. Config GET/API masks
  secrets; channel vault references are channel-scoped.
- **Network exposure:** bind `127.0.0.1` by default. For LAN/remote access use
  TLS (`api.tls_cert`/`api.tls_key`) or a hardened reverse proxy; when using a
  proxy set `api.trust_proxy = true` and a strong `api.setup_token`. Keep the
  web port off untrusted networks; optional go2rtc API/RTSP are loopback-only
  behind the authenticated proxy, and only WebRTC media becomes external when
  `restream.public_host` is explicitly configured (firewall that UDP/TCP port).
- **Privacy/retention:** set deliberate event retention, snapshot policy,
  recording days/quotas and log retention; use DSR export/delete
  (`vigil people export/delete`, events delete) and audit export; keep
  `docs/compliance` notices/DPIA/RoPA reviewed by counsel. This repository is
  not legal advice.
- **Disk full:** recording fails visibly with status/errors; `max_size_gb` and
  `min_free_gb` emergency deletion protect the host. Monitor free space and
  test a restore drill quarterly.
- **Upgrades:** read `CHANGELOG.md` and `docs/releases/3.3.2.md`; back up first;
  run the suite if building from source; keep artifacts/version matched.

## 4. Honest market fit (theoretical, not field-certified)

Legend: **Good** = credible fit for the documented small-site scope with
appropriate hardware and calibration; **Conditional** = works but needs
pilot/validation or extra setup; **Poor** = do not sell/deploy as-is.

| Segment | Typical scale | Fit | Honest reasoning |
|---|---|---|---|
| Home lab / privacy-conscious household | 1–4 cams | **Good** | Local-first, no cloud/telemetry, simple web UI, face recognition optional, 24/7 stream-copy recording, PWA/mobile browser. Needs a local always-on machine and disk. |
| Small office / clinic / studio | 4–16 cams | **Conditional** | Viable if you keep camera count modest, use sub-streams for analysis, calibrate face thresholds on-site, provide consent/signage, and test a real camera/network pilot. Windows/Linux install works; per-user TOTP/2FA is available but enterprise SSO is absent; motion/event recording stays stream-copy with gating (OpenCV fallback is CPU-heavy); object/rules/liveness need your own validated models. |
| Retail / small warehouse | 8-16 cams + event alerts | **Conditional** | Recording/playback/export and webhook/MQTT/email alerts fit; object detection/rules and a canvas zone/rule editor exist, but object/rules models still need your own validation, there is no physical ONVIF/PTZ certification and no 64+ camera proof. Use for loss/incident review, not for life-safety or high-stakes automated enforcement. |
| Residential multi-site / property management | 16+ sites | **Poor** | No multi-site/failover/central federation, no mobile native apps, no cloud; each site is a separate local deployment. |
| Legal / evidence chain-of-custody | Any | **Conditional/Poor** | Exports, hashes on snapshots, audit logs, retention and DSR tooling exist, but there is no certified forensic chain-of-custody, signed export manifest, tamper-evident log or legal validation. Use as an operational supplement only with your own procedures/counsel. |
| Enterprise VMS / large campus / critical infrastructure | 64–1000+ cams | **Poor** | Not an enterprise VMS: no failover/multi-site, no enterprise integrations/federation, no certified 24h T3/T4 soak, no physical ONVIF matrix, no enterprise SSO, no vendor support. |
| OEM / SDK recognition module | 1–16 cams per box | **Conditional** | The local HTTP API/auth/recording/notification stack and calibrated face pipeline can be embedded for local-first pilots; public API stability/OpenAPI and headless model licensing for commercial InsightFace use still need commercial terms. |

### What is deliberately not claimed

- Not verified at T1/T2 1-hour 4MP or T3/T4 24-hour soak on reference hardware;
  64–128 camera numbers are synthetic short smokes (record-only), not
  certifications.
- No physical ONVIF/RTSP camera/PTZ interoperability certification; virtual
  devices and fixtures pass.
- No validated liveness/spoof-rejection model or accuracy claim; optional hook
  only. Optical spoofing is possible; Diagnostics/doctor report
  `validated: false` and the caveat.
- No SSO, multi-site failover, native mobile apps, semantic search, LPR, audio
  analytics, or synchronized multi-camera scrub. Per-user TOTP/2FA is available
  (authenticator code plus single-use recovery codes), and zones/rules have a
  canvas editor on `/zones`.
- InsightFace weights are non-commercial research only; dlib/NanoDet/COCO
  terms and FFmpeg/OpenCV LGPL/patent questions require counsel review before
  commercial redistribution.
- Windows installer is unsigned; macOS/CoreML/VideoToolbox and Linux ROCm are
  unverified on this host. Local Docker build was not re-run for 3.2.0-3.3.2
  because the host daemon was unreachable; CI buildx covers amd64+arm64.
- The full developer environment with the optional InsightFace extra reports
  Pillow 13.0.0 `CVE-2026-137940` (no fixed release yet). The shipped 3.3.2
  Windows bundle explicitly excludes `PIL`/Pillow and `release_check.ps1`
  enforces its absence; core/default installs do not require Pillow.

## 5. Pre-pilot acceptance checklist (practical)

1. `vigil doctor --json` shows expected backend/storage/API status and no
   unexpected config warnings.
2. Add 1–2 real cameras; live tiles animate; events/snapshots arrive; a
   recorded segment appears and plays; export a clip (and a redacted clip).
3. Size storage and verify free space/quota; restart the host and confirm
   recordings resume with no gaps beyond camera outage.
4. Trigger a real alert to each channel you will rely on; inspect delivery log.
5. Create viewer/operator/admin accounts; confirm RBAC; export audit CSV.
6. Create and restore a backup in a staging data directory before relying on
   it.
7. Re-run calibration on your own enrolled people/cameras; record liveness/
   object/rules limitations with the customer.
8. Only then decide the segment fit and scale; do not assume 64+ camera or
   enterprise parity from this build alone.

## Web UI, desktop launch, TOTP and artifact defaults (3.3.x)

- **Launching the desktop/web app:** double-click `Vigil.exe`, complete the
  first-run wizard once, then use **Open Web UI** in the desktop top bar or the
  Start-menu **Vigil (Web UI + Desktop)** shortcut (`Vigil.exe --web`). The
  local web UI is `http://127.0.0.1:8080` while the desktop app is running.
  Headless/source users run `vigil serve` after setup.
- **Desktop and web UI:** Frigate-style slim icon rail, top bar, rounded cards,
  Live tile overlays and Events snapshot gallery with Alerts/Detections/Motion
  pills. The 3.3.2 interface uses a neutral graphite palette, off-white/dark
  primary buttons, crisp whitish grid hairlines, 4px spacing and the Vigil
  eagle emblem/wordmark across the shell, login, setup wizard and icons. The
  web UI shares Events gallery cards, Live tiles, playback timeline/export,
  Cameras/People/Users forms, Notifications channel CRUD/test, Models
  license-gated fetch, `/zones` canvas polygon/line editor with rules CRUD,
  and Settings tabs (Essentials + Advanced TOML) preserving includes/profiles
  and vault secrets.
- **Windows bundle contents:** PyAV, ONNX Runtime, Python InsightFace package,
  pywin32 and CPU dlib 20.0.1; **no** model weights and **no** Pillow/PIL.
  Docker and the Linux installer install distro FFmpeg and
  `.[record,onnx,mqtt]`, so fresh installs record copy-mode H.264 rather than
  `mp4v`.
- **Per-user TOTP/2FA** is available (authenticator code + single-use recovery
  codes); configure `api.allowed_hosts` when listening off loopback.
- **Optional go2rtc/WebRTC:** fetch with `scripts/fetch_go2rtc.py`; Vigil's
  authenticated `/restream/...` proxy relays both HTTP pages and WebSocket
  signaling. API/RTSP stay loopback-only; set `restream.public_host` to
  expose/advertise WebRTC media on `webrtc_port`, and keep that UDP/TCP port
  reachable from clients. MJPEG works without go2rtc.
