# Remaining competitive work — implementation plan (v3.3 → v3.6)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

> **Implementation status (26 December 2026):** the locally-actionable code and tests for Tasks 1-17 were delivered in the v3.3 line (3.3.0 + 3.3.1), with the 3.3.2 UI/branding/release-hardening refresh on top. External verification gates (T1-T4 reference-hardware soaks, physical multi-vendor ONVIF/PTZ and hardware decode, validated liveness model, signed clean-VM installer/service run, legal review, and optional Pillow CVE exposure in developer environments) remain open and are recorded in `docs/releases/3.3.2.md`, `docs/releases/3.3.1.md` and `docs/capability-matrix.md`.

**Goal:** Close the gap between Vigil 3.2.0's implemented P0 feature surface and a genuinely competitive, verifiably working free/open-source NVR and PC-NVR-scale product: working default artifacts, a usable web UI, authenticated remote live view, real hardware/RTSP/ONVIF evidence, and hardened analytics.

**Architecture:** Keep the existing `AppContext` thread model, `LatestFrame` display invariant, bounded drop-oldest inference queue, single DB writer for events/notifications, local-only SQLite and encrypted vault. Add only: a reliable media dependency + stream-copy gated recorder, split/extended web handlers, an authenticated proxy in front of the optional loopback go2rtc sidecar, a real hardware-decode source, a Windows service wrapper, and validation harnesses. No rewrite to a different architecture.

**Tech Stack:** Python 3.12–3.14, PySide6 (optional), OpenCV, SQLite/SQLAlchemy, stdlib HTTP server, FFmpeg or PyAV (stream copy), ONNX Runtime, optional InsightFace, go2rtc (MIT, optional), Inno Setup, Docker, pytest, Playwright (browser E2E, dev/test only).

**Spec:** Historical strategy and gap analysis: `docs/competitive-plan.md` §13.7, `docs/development.md` §8, and the independent v3.2.0 audit (2026-12-25). This document is the actionable successor for all remaining work.

## Global Constraints

- Free, non-profit, MIT code. No paid tier, cloud service, accounts, telemetry, or sponsorship tied to model weights.
- Never bundle model weights or NVIDIA CUDA/cuDNN DLLs by default; every model weight is user-fetched with explicit license acceptance, pinned SHA256/size and a license notice.
- InsightFace pretrained packs remain non-commercial research only; no GPL FFmpeg/libx264 builds; LGPL notices/source offer for Qt/FFmpeg/PyAV; any new dependency or detector model is license-audited before merging.
- Python floor is 3.12 (CI covers 3.12, 3.13, 3.14).
- Display reads only `LatestFrame` (capacity 1). No model call, recording write, storage cleanup, or network request runs on the display/capture path. Inference queue stays bounded drop-oldest.
- Events/notifications are written by the single DB writer thread; user-initiated short transactions stay short; `recording_segment` index stays rebuildable.
- Schema upgrades create a private pre-migration backup; config schema 2 stays backward compatible with additive fields; every new field is live-applied or explicitly documented as next-launch.
- Secrets stay in the platform vault, are masked in API/config rendering, and are never accepted from stale masked values after a destination change.
- No claim of parity/T1–T4/ONVIF/GPU support until raw evidence is published in `docs/benchmarks.md` or a linked report.

## Review Focus

The five failure modes most likely to bite a real user, each pinned to a task below:

1. A fresh Windows bundle/Docker image records `mp4v` MP4 that Chromium/Firefox cannot play, or records `opencv_reencode` at high CPU instead of stream copy. Pinned in Task 1, Task 3, Task 4.
2. Motion/event recording loses pre/post-roll across 10 s segment boundaries, or records idle time continuously. Pinned in Task 3.
3. The optional go2rtc WebRTC link points remote browsers at `127.0.0.1` or exposes an unauthenticated sidecar. Pinned in Task 7.
4. "Hardware decode" is configured but actually runs software; diagnostics claim otherwise. Pinned in Task 9.
5. New web forms lose masked secrets, drop included config sections/profiles, or let a scoped viewer mutate `/api/config` / model fetches. Pinned in Task 5, Task 6, Task 16.

## Verified baseline (2026-12-25)

- v3.2.0, commit `35ffc6d`; clean Python 3.12.10 + PySide6 6.12.1 + paho-mqtt venv: **693 passed, 15 skipped**; license check **18 components / 7 model notices**; SBOM generated; `core_benchmark` matches docs.
- `dist/Vigil` (348.9 MB) contains only OpenCV's `opencv_videoio_ffmpeg*.dll` + ONNX Runtime CPU; **no `ffmpeg.exe`, no PyAV, no dlib, no InsightFace package, no model weights, no CLI/scripts**; installer is GUI-only and unsigned; no Windows service.
- `Dockerfile` default image has **no ffmpeg/PyAV/onnxruntime/models and no extras**; CI only smoke-tests `/api/health`.
- `deploy/install_linux.sh` builds dlib and fetches dlib models but installs **no ffmpeg, no `[onnx]`, no `[record]`**.
- Tests have **no browser automation** (JS only syntax-checked); scale "soaks" are synthetic short runs: 8 cams × 60/120 s at 640×360 with `FakeSource` analysis; 32/64/128 cams are 3–5 s 160×120 record-only local files.
- ONVIF tested only against fixtures and two virtual HTTP devices; no physical camera/PTZ certification.

---

## Milestone 1 — v3.3 "Batteries-included NVR"

**Scope:** Default artifacts (Windows bundle, Docker, Linux installer) produce browser-playable H.264 stream-copy recordings and can fetch/enable face + object models; motion/event recording no longer forces OpenCV re-encode; browser E2E gate in CI.
**Estimate:** 4–6 person-weeks.
**Exit gate:** Fresh Docker image and fresh Windows bundle record H.264 without system FFmpeg; Playwright flow passes (login → add camera → record → play in Chromium → export); `doctor` reports media/model status honestly.

### Task 1: Bundled media stack and recording configuration

**Files:**
- Modify: `pyproject.toml`, `packaging/vigil.spec`, `scripts/build_cpu.ps1`, `scripts/setup_env.ps1`, `Dockerfile`, `docker-compose.yml`, `deploy/install_linux.sh`, `src/vigil/config/models.py`, `src/vigil/video/recording.py`, `src/vigil/diagnostics.py`, `src/vigil/licenses.py`, `THIRD_PARTY_LICENSES.md`, `config.example.toml`, `docs/dependencies.md`, `docs/packaging.md`, `docs/linux-server.md`
- Test: `tests/video/test_media_stack.py`, `tests/test_packaging_assets.py`, `tests/test_linux_deploy.py`, `tests/config/test_competitive_config.py`

**Interfaces:**
- `RecordConfig.ffmpeg_bin: str = ""` (explicit path; empty = bundled/system autodetection).
- `recording.backend_status(global_record, camera_record, ffmpeg_bin=None) -> BackendStatus` keeps returning `mode` in `off | ffmpeg_copy | pyav_copy | opencv_reencode | unavailable` with a non-empty `reason`.
- `diagnostics` gains `media`: `{ffmpeg_path, ffmpeg_source: "config|env|path|bundled|none", ffmpeg_version, pyav_available, record_backends: {camera_id: {mode, available, reason}}}`.

- [ ] **Step 1: Write failing tests**

In `tests/video/test_media_stack.py`:
- `test_ffmpeg_bin_config_selects_copy_backend`: monkeypatch `shutil.which` to return `None`, create a fake executable path, assert `backend_status` returns `ffmpeg_copy` and reason mentions the configured path; assert `ffmpeg_path(explicit)` uses `RecordConfig.ffmpeg_bin`.
- `test_bundled_ffmpeg_is_detected_on_frozen_bundle`: set `sys.frozen = True` (monkeypatch) and create `Path(sys.executable).parent / "ffmpeg.exe"` (or `_internal/ffmpeg` as implemented), assert it is chosen before `which("ffmpeg")`.
- `test_doctor_reports_media_sources`: assert the diagnostics/doctor report includes the `media` keys and never reports `ffmpeg_copy` when no binary exists.
- In `tests/test_packaging_assets.py`: assert `Dockerfile` installs `ffmpeg` and defaults extras to include `record`, `onnx`, `mqtt`; assert spec collects `av` and the console CLI entry; assert `deploy/install_linux.sh` installs `ffmpeg` and `.[record,onnx,mqtt]` (dlib handled separately).
- Run: `pytest tests/video/test_media_stack.py tests/test_packaging_assets.py tests/test_linux_deploy.py -q` → FAIL.

- [ ] **Step 2: Implement config and detection**

- Add `ffmpeg_bin` to `RecordConfig` (validated literal string, no shell expansion), `config.example.toml`, and wire through `RecordingManager`/`CameraRecorder._ffmpeg_bin` and `ffmpeg_path` resolution order: explicit config path → `VIGIL_FFMPEG` env → frozen bundled binary → `shutil.which("ffmpeg")`.
- Extend `diagnostics.py` report and `vigil doctor` human/JSON output with the `media` block. Never execute the binary on config validation; version probe is best-effort with short timeout at doctor/report time only.
- Update the Settings audit/docs row; add `ffmpeg_bin` as next-launch/restart-recorder or live-applied (recreate recorders) and test whichever is chosen.

- [ ] **Step 3: Ship media stack in artifacts**

- `pyproject.toml`: add `record` extras already exists (`av>=12`); add `mqtt` already exists; ensure Windows release build installs `.[gui,record,onnx,mqtt]` and (once license audit is recorded) `insightface` for Task 2.
- `Dockerfile`: `apt-get install -y --no-install-recommends ffmpeg` (Debian package; do not redistribute Vigil-built binaries), default `VIGIL_EXTRAS="[record,onnx,mqtt]"` (overridable build arg), keep non-root `vigil` user, loopback/default behavior; add optional build arg `VIGIL_EXTRAS="[record,onnx,mqtt,insightface]"` documented, no model weights.
- `deploy/install_linux.sh`: install `ffmpeg` with existing apt prerequisites; install `.[record,onnx,mqtt]` in the venv (dlib/`--insightface` flow unchanged); keep root-owned staging and service hardening.
- Windows bundle: include PyAV wheels and (if the Task 2 build flag is set) InsightFace package + ONNX Runtime CPU; add `packaging/cli_entry.py` and a second console executable `vigil-cli.exe` (or a separate `build_cli.ps1`) calling `vigil.cli:main`; verify `av` wheel is LGPL-compatible and record its FFmpeg source notice in `THIRD_PARTY_LICENSES.md`/license check before merging.
- Update `docs/dependencies.md`, `docs/packaging.md`, `docs/linux-server.md` with what each artifact now includes and the remaining limits.

- [ ] **Step 4: Verify**

Run: `pytest tests/video/test_media_stack.py tests/test_packaging_assets.py tests/test_linux_deploy.py tests/test_diagnostics.py -q` → PASS.
Run: `python scripts/license_check.py` → PASS with new component notices.
Run: `docker build --build-arg VIGIL_EXTRAS='[record,onnx,mqtt]' -t vigil:check .` (if Docker is available in CI) and confirm `ffmpeg -version` inside the image; do not block local development on a broken Docker Desktop host — CI is the gate.

### Task 2: Model manager in web/CLI and face-capable Windows bundle

**Files:**
- Modify: `src/vigil/model_manager.py`, `src/vigil/web/server.py`, `src/vigil/cli/models.py`, `src/vigil/cli/__init__.py`, `packaging/vigil.spec`, `src/vigil/licenses.py`, `THIRD_PARTY_LICENSES.md`, `docs/models.md`, `docs/real-world-usage.md`
- Create: `src/vigil/model_fetch.py` (move reusable license-gated fetch/verify logic for InsightFace and registry models), `src/vigil/web/static/models.js` (or inline page script), `tests/test_web_models.py`, `tests/test_frozen_cli.py`
- Test: `tests/test_web_models.py`, `tests/test_competitive_completion.py`, `tests/test_packaging_assets.py`

**Interfaces:**
- `GET /api/models` (permission `settings.view`) → `{models: [{id, kind, filename, installed, verified, license, notice, size_bytes, source, fetched_path}], backends: {face: status, detection: status}}`.
- `POST /api/models/fetch` (permission `settings.edit`, CSRF, audit `models.fetch`) body `{id, accept_license: true|false}` → `{ok, id, path, license}`; rejects `accept_license=false` with 400 and no download; HTTPS-only, SHA256/size pinned, no unpinned registry entry.
- `POST /api/models/verify` (same permission/audit) → verifies installed files and returns per-model status.
- `vigil models list|verify|fetch|remove` remains the CLI equivalent; `vigil-cli.exe` is the frozen entry point.

- [ ] **Step 1: Write failing tests**

- `test_models_api_requires_license_and_admin`: no license acceptance → 400/no writes; viewer/operator forbidden; admin with CSRF succeeds using a fake fetch transport; audit row written.
- `test_models_api_never_exposes_license_secret_or_unpinned_url`: fetch failure leaves no partial file; verify rejects modified file.
- `test_insightface_fetch_routes_through_model_manager`: fake/injected downloader with a tiny valid test archive writes `MODEL.LICENSE.txt` and returns path; absent license acceptance → refusal.
- `test_frozen_cli_entry_exists_in_spec`: `packaging/vigil.spec` or build script references `cli_entry.py` and a `vigil-cli` executable.
- Run tests → FAIL.

- [ ] **Step 2: Implement**

- Refactor `scripts/fetch_insightface.py` verification/extraction into `vigil/model_fetch.py`; keep the script as a thin wrapper for backwards compatibility and keep pinned archive SHA256/member sizes behavior.
- Add registry entries for InsightFace `buffalo_s`/`buffalo_sc`/`buffalo_l` (kind `face`, license non-commercial research, notice text, pinned archive hash/size, extraction allowlist only `det_*.onnx`, `w600k_*.onnx`, license file).
- Add `/models` web page or Settings section: shows license text, status, fetch/verify/remove buttons, explicit checkbox/confirm for license acceptance; link from Diagnostics and People/Settings. Include `models.js` static asset in `_STATIC_FILES`, CSP and service-worker precache list.
- Build Windows release artifacts from a build env with `insightface` + `onnxruntime` CPU (no weights); ensure PyInstaller spec collects them and the frozen app can load a fetched pack after enabling `face.detector = "insightface"` in web settings. `dlib` remains source/optional.
- Update docs: what the bundle contains (packages, not weights), how to fetch a pack, license notice.

- [ ] **Step 3: Verify**

Run: `pytest tests/test_web_models.py tests/test_competitive_completion.py tests/test_packaging_assets.py -q` → PASS.
Run: `pytest tests/analysis/test_insightface_backend.py tests/test_fetch_insightface.py -q` with an optional model pack if available → PASS; without pack, skips remain honest.
Manual/frozen smoke: build bundle with InsightFace installed, start offscreen, confirm `/api/models` lists packs and the CLI entry runs `models list`.

### Task 3: Stream-copy gated recording for motion and event modes

**Files:**
- Modify: `src/vigil/video/recording.py`, `src/vigil/storage/recordings.py`, `src/vigil/core/records.py` (if event metadata needed), `config.example.toml`, `docs/architecture.md`, `docs/real-world-usage.md`, `docs/benchmarks.md`
- Create: `tests/video/test_recording_modes.py`

**Interfaces:**
- `RecordingManager` always uses the selected stream-copy backend (`ffmpeg_copy`/`pyav_copy`) for `mode in ("continuous", "motion", "event")`; it never rewrites `codec` to `h264`/OpenCV for gating.
- `ActivityWindow` tracker inside `RecordingManager` consumes EventBus events (`motion`, face/object/rule/camera events) and answers `should_keep(camera_id, start_ts, end_ts)` using `pre_capture_s`/`post_capture_s`; pending segments not overlapping any activity window within the post-window are discarded from cache; overlapping segments are committed with `has_motion`/`has_event` flags.
- `RecordingStore.mark_flags(camera_id, start_ts, end_ts, has_motion=None, has_event=None)` updates overlapping committed rows.
- `ClipService.export_clip` stream-copies H.264 segments; OpenCV fallback only for the explicit fallback path.

- [ ] **Step 1: Write failing tests**

- `test_motion_mode_uses_stream_copy_not_opencv`: build manager with fake backend marker `ffmpeg_copy`, assert recorder's effective `codec=="copy"` and backend mode; currently fails because manager rewrites to `h264`.
- `test_gated_recording_commits_only_event_window`: fake clock/segment commits: idle segments outside `pre_capture_s`/`post_capture_s` are never added to the DB and their cache files are removed; segments overlapping a bus event at `t` within the window are added with `has_event=True`; assert pre-roll at `t - pre_capture_s` and post-roll at `t + post_capture_s` are retained and older/newer idle segments dropped.
- `test_event_at_segment_boundary_retains_both_segments`: event at `t = segment boundary ± 0.1 s` retains both adjacent segments (no lost pre-roll).
- `test_clip_export_from_gated_segments_is_browser_compatible_codec`: write a small H.264 fixture via ffmpeg (skip cleanly if ffmpeg missing in unit env; CI has it), record via gated path, export clip, run `ffprobe` (if available) asserting `codec_name=h264`; never assert `mp4v` as expected browser output.
- Run → FAIL for motion/event gating and codec.

- [ ] **Step 2: Implement**

- Remove the `effective = record_config.model_copy(update={"codec": "h264"})` workaround; keep `codec="h264"` only as an explicit user-requested fallback if needed, documented as re-encode.
- Add an activity window ring buffer in `RecordingManager`: subscribe to the bus whenever any camera uses motion/event mode; record per camera `(kind, ts_start, ts_end)` activity intervals with small thread-safe state; the existing `_should_record` polling gate is replaced by a segment commit filter (for FFmpeg/PyAV copy, segment files appear in cache after rotation; decide keep/drop after the post window elapses). Ensure the last segment is force-finalized on stop and passed through the same filter (subject to pre/post window or if event happened).
- For motion/event mode on the OpenCV fallback (no ffmpeg/PyAV), gate frames as today but mark backend `opencv_reencode`, emit a startup warning and Diagnostics note that fallback output is `mp4v` and browser playback may fail; do not present it as equivalent.
- Persist flags at commit time; update existing rows if events arrive slightly after a committed segment (within post window) via `mark_flags`.
- Tests for cache cleanup race, restart/shutdown, and `mode=off` unchanged behavior.

- [ ] **Step 3: Verify**

Run: `pytest tests/video/test_recording_modes.py tests/video/test_recording_competitive.py tests/storage/test_competitive_storage.py -q` → PASS.
Run: `pytest tests/test_http_competitive.py` (or relevant playback API tests) → PASS.
Update `docs/architecture.md` (gated stream-copy behavior) and `docs/real-world-usage.md` (no longer claim motion/event requires OpenCV re-encode; state fallback limitation honestly).

### Task 4: Browser E2E harness and CI gate

**Files:**
- Create: `tests/browser/conftest.py`, `tests/browser/test_nvr_flow.py`, `scripts/make_h264_fixture.py` (uses system `ffmpeg` in CI or bundled fixture generation)
- Modify: `pyproject.toml` (`browsertest = ["playwright>=1.40"]`; verify Apache-2.0 license and add to license inventory), `.github/workflows/ci.yml` (new `browser-e2e` job installing Playwright + Chromium + ffmpeg, running synthetic server), `docs/development.md` (run instructions)

**Interfaces:**
- Test fixtures start `vigil serve`/`WebApp` on `127.0.0.1:<ephemeral>` with temp config/data; create admin via setup token/UI; add a local H.264 video camera via UI/API; wait for a committed recording segment; exercise browser flows.
- Skip marker `browser` if `playwright` missing; CI job runs it as a required gate.

- [ ] **Step 1: Write the failing browser test**

`test_nvr_flow.py`:
- `test_login_add_camera_record_playback_export`: Playwright Chromium → `/setup` or setup CLI + `/login` → fill login → go to Cameras → add local H.264 clip camera via form → wait until `/api/recordings` returns a segment → open `/playback`, select camera, load; assert `<video>` loads and `duration > 0` and `readyState >= 2`; click a segment and assert playback advances `currentTime`; export clip from Playback form, capture download, verify bytes start with MP4 signature and contain `ftyp`; `ffprobe` codec is `h264` (if available).
- `test_events_page_shows_thumbnail_and_opens_clip` (can initially cover event list; deeper UI tests added in Task 5).
- Run against current code → FAIL (timeline may load, but default artifact/MP4V/Chromium decode fails; at minimum assert codec/playback catches it).

- [ ] **Step 2: Implement harness and CI job**

- Add `tests/browser/conftest.py` launching the server subprocess (or thread) with an ephemeral port and polling `/api/health`, deterministic cleanup including child processes; Windows/Linux compatible paths.
- Add `scripts/make_h264_fixture.py` (uses `ffmpeg -f lavfi -i testsrc2 ... -c:v libx264` in CI; on Windows CI install FFmpeg or ship a tiny generated sample only in test temp artifacts — do not commit media).
- CI job: Ubuntu runner, install `ffmpeg` (distro package), `pip install -e ".[dev,browsertest]"`, `playwright install --with-deps chromium`, run `pytest -m browser -q` and upload screenshots/trace on failure.
- `docs/development.md`: how to run locally and what the gate proves.

- [ ] **Step 3: Verify**

Run: `pytest -m browser -q` locally (if Playwright/Chromium installed) and in CI → PASS.
Run full suite: `pytest -q` → still 693+ passed; no skipped browser tests in CI.

---

## Milestone 2 — v3.4 "Usable competitive UI and remote access"

**Scope:** The web UI becomes an actual management console (camera edit/ONVIF click-to-add, people editing, notification/settings/model/users forms), playback becomes usable across segments with overlays, authenticated remote WebRTC/MSE restream works, and Windows gets a service + validated installer.
**Estimate:** 7–10 person-weeks.
**Exit gate:** A non-expert can complete add/edit camera, record, play, export, configure a channel, manage users/models from a browser with no TOML editing; remote browser on LAN reaches authenticated WebRTC via Vigil; Windows service starts on boot in a clean VM.

### Task 5: Split web views and add camera, people, and user management UI

**Files:**
- Modify: `src/vigil/web/server.py`, `src/vigil/web/ui.py`, `src/vigil/web/static/app.js`, `src/vigil/web/static/app.css`, `src/vigil/web/static/sw.js`, `src/vigil/web/auth.py`
- Create: `src/vigil/web/pages/` (`cameras.py`, `people.py`, `users.py`, `common.py`) or equivalent extracted renderers; `tests/web/test_web_ui_flows.py`
- Test: `tests/web/test_web_ui_flows.py`, `tests/web/test_web_competitive.py`, `tests/browser/test_ui_flows.py`

**Interfaces:**
- Keep existing route URLs and response shapes; extract page HTML builders out of `server.py` into focused modules with functions `render_cameras_page(ctx, principal, request) -> str` etc., without changing rendered behavior in this task except the new forms below.
- Add UI forms using existing APIs (no new backend shapes unless needed):
  - Camera edit form on Cameras page (`PUT /api/cameras/<id>` with name/source/streams/enabled/profile); ONVIF discovery results render actionable rows with "Add camera" prefilled (host, profile token) and profile dropdown after profile lookup; PTZ profile field uses discovered profile tokens.
  - People edit form (`PATCH /api/people/<id>`) for name, alias, role, enabled, notify, watchlist, threshold override; delete photo button (`DELETE /api/people/<pid>/photos/<image_id>` — add endpoint if missing); unknown cluster cards with a crop/snapshot thumbnail (add `GET /api/clusters/<id>/crop` or reuse snapshot id, audited/rbac).
  - Users page: edit role/enabled, delete user, create one-time API key display, revoke key buttons; all permission-checked and audited in handler.
- CSRF on all forms; escape all user-controlled values; masked secrets never sent in forms (write-only password fields; blank means unchanged).

- [ ] **Step 1: Write failing API/UI tests**

- `test_camera_edit_form_updates_and_keeps_vault_secret`: create camera with `vault` source; PUT edit name/enabled with `source` unchanged/blank secret; assert name changed, vault secret not clobbered, audit row exists; viewer/operator denied.
- `test_people_edit_flags_and_photo_delete`: PATCH sets watchlist/notify/threshold; delete photo removes file under person folder only, DSR semantics documented; old photo path rejected.
- `test_user_role_enable_delete_and_last_admin_guard`: via web endpoints; last enabled admin cannot be disabled/deleted; scoped key cannot call.
- `test_page_renders_forms_for_admin_not_for_viewer`: response contains form controls with escaped values; viewer sees read-only table and no mutation forms/buttons.

- [ ] **Step 2: Implement extraction and forms**

- Move page builders from `server.py` into `web/pages/*.py` with shared helpers in `common.py`; update imports/routes; keep HTML escaping via helper; do not change CSP or auth semantics. Keep `server.py` as HTTP/auth/RBAC/route core only.
- Add the missing endpoints (camera PUT exists; photo DELETE, cluster crop if needed) with explicit RBAC permissions, CSRF, audit, and validation; add permissions to role maps if new permission names are introduced.
- Implement forms and client-side API submission wiring in `app.js`; keep progressive enhancement/no Node build; update service-worker precache.

- [ ] **Step 3: Verify**

Run: `pytest tests/web/test_web_competitive.py tests/web/test_web_ui_flows.py -q` → PASS.
Run: `node --check src/vigil/web/static/app.js` → PASS.
Run Playwright `tests/browser/test_ui_flows.py` (add flows in Task 4 harness style): admin edits camera, edits person, adds user, disables user, sees audit entries.

### Task 6: Notifications, settings, and model/credentials UI

**Files:**
- Modify: `src/vigil/web/server.py`, `src/vigil/web/pages/` (new `settings.py`, `notifications.py`, `models.py`), `src/vigil/web/static/app.js`, `src/vigil/notify/notifier.py` or `src/vigil/notify/channels.py`, `src/vigil/config/models.py` (only if add `test` helper), `src/vigil/licenses.py`
- Create: `src/vigil/web/static/settings.js` (optional split)
- Test: `tests/web/test_web_notifications_ui.py`, `tests/web/test_web_settings_ui.py`

**Interfaces:**
- Notification channel CRUD via web/API (uses `NotificationsConfig.channels`): `GET/POST/PATCH/DELETE /api/notifications/channels` (new endpoints, permission `notifications.edit` or `settings.edit`; audit); passwords/tokens are masked; changing destination requires re-entering secret (extend existing `_restore_config_secrets`/masking logic to channel form routes); `POST /api/notifications/channels/<id>/test` sends a test message through the adapter and writes a delivery log row with status (audit).
- Settings page: keep raw TOML as an "Advanced" tab, add generated form sections for recording, hardware/acceleration, detection/liveness, notifications, profiles/rules list (at least read/edit of key fields), privacy, backup, API/restream; validation preview/diff and apply; masked/vaulted secret fields are never prefilled with values; server-side validation uses existing `VigilConfig` and preserves includes/profiles.
- Models page from Task 2 wired into navigation; `GET /api/models` shows backends/status.

- [ ] **Step 1: Write failing tests**

- `test_notification_channel_crud_masks_secrets_and_preserves_on_unchanged_destination`: create webhook channel with `secret`; GET/POST returns masked value; PATCH changing only name keeps secret; PATCH changing URL without new secret → 400; changing URL with new secret updates vault; operator forbidden; audit recorded.
- `test_notification_test_endpoint_records_delivery_and_no_network_when_disabled`: mock runner; disabled channel returns status `disabled`; enabled sends once, failure recorded without leaking secret.
- `test_settings_form_save_round_trips_profiles_includes_and_masked_secrets`: load config with include/profiles; post form changes; saved TOML retains profiles/includes; secrets blank means unchanged; invalid field returns 400 and leaves config untouched; settings save uses pre-mutation validation.
- `test_models_page_wired_into_nav_and_permissions`: viewer cannot POST fetch, admin can.

- [ ] **Step 2: Implement**

- Add channel CRUD/test endpoints and handlers, reusing `ChannelConfig` validation and the existing secret masking/restoration helpers; make sure secrets are stored in the vault and destination-change rule still applies.
- Build settings page with tabs: "Essentials" (record, hardware, detection, privacy, backup), "Advanced (TOML)", "Profiles & schedules" summary; form values marshal to `VigilConfig`; raw TOML stays escaped; save path calls the same `save_config` vault-aware code.
- Wire model page/nav; add channel management controls to Notifications page, test-send button showing returned status/reason.

- [ ] **Step 3: Verify**

Run: `pytest tests/web/test_web_notifications_ui.py tests/web/test_web_settings_ui.py tests/web/test_web_competitive.py -q` → PASS.
Run Playwright `test_ui_flows.py` extension: add webhook channel via UI, verify masked display, save settings, fetch model with fake/mocked network or real NanoDet if network available in CI (unit tests use injected fetcher; browser test may stop at license gate if offline — make CI network optional and assert status).

### Task 7: Authenticated remote restream (go2rtc proxy + bundled binary)

**Files:**
- Modify: `src/vigil/video/restream.py`, `src/vigil/web/server.py`, `src/vigil/config/models.py` (`RestreamConfig` fields `public_host`, `proxy_enabled` default true?), `src/vigil/core/app_context.py`, `src/vigil/web/static/app.js`, `src/vigil/web/pages/live.py`, `docs/linux-server.md`, `docs/platforms.md`, `src/vigil/licenses.py`
- Create: `src/vigil/web/restream_proxy.py` (HTTP/WebSocket proxy with session auth), `scripts/fetch_go2rtc.py` or bundled pinned binary in build scripts with SHA256, `tests/web/test_restream_proxy.py`
- Test: `tests/video/test_restream.py` (new), `tests/test_competitive_completion.py`

**Interfaces:**
- go2rtc stays bound to `127.0.0.1` only, config generated private; `Go2RtcManager` remains single lifecycle owner.
- Vigil new endpoints:
  - `GET /restream/<camera_id>/stream.html` (permission `live.view`, session auth or redirect to login) proxies go2rtc stream page HTML with rewritten relative URLs under `/restream/<camera_id>/...`.
  - `ANY /restream/<camera_id>/proxy/<path:...>` or specific API/WebSocket routes proxy to the configured loopback go2rtc api_port after auth/RBAC; never proxy arbitrary hosts or let URL path escape.
  - `POST /restream/<camera_id>/session` (or embed API key in same-origin page)… keep simple: cookie-auth same-origin proxy; WebRTC WHEP/WS endpoints proxied with `Origin`/`Host` checks; verify actual go2rtc endpoints in spike.
- `Go2RtcManager.camera_endpoint()` returns relative Vigil URLs (`/restream/<id>/stream.html`) when `restream.enabled and running`, never `http://127.0.0.1:...` to remote clients; include explicit `local_only_note` when binary missing.
- `RestreamConfig` optional `public_host` (for WebRTC ICE candidate) and `enabled` unchanged default false.

- [ ] **Step 1: Write failing tests**

- `test_stream_url_is_relative_vigil_proxy_not_loopback`: with fake running manager, `/api/cameras/front/restream` returns `/restream/front/stream.html`; `127.0.0.1` absent from returned browser URL.
- `test_restream_proxy_requires_auth_and_live_permission`: unauthenticated GET/POST to `/restream/...` → 401/redirect; viewer with live.view allowed; disabled user denied; path traversal rejected; upstream host always loopback go2rtc port, never attacker-supplied.
- `test_proxy_preserves_same_origin_and_filters_hop_headers`: fake upstream HTTP server returns known body; assert response body returned, `Via`/`X-Forwarded` not blindly forwarded, `Host`/`Origin` checked; upstream 5xx mapped honestly.
- `test_go2rtc_config_remains_loopback_and_binary_hash_pinned`: already partly covered; extend for fetch script pinned SHA256/license; missing binary keeps MJPEG fallback.

- [ ] **Step 2: Implement**

- Implement `restream_proxy.py` using stdlib `http.client`/websockets? WebSocket proxying over stdlib is nontrivial; either use a small dependency (e.g., `websockets` BSD-3, verify) or implement an authenticated relay only for HTTP API + make a simple WHEP/WebSocket proxy by tunneling sockets. Spike actual go2rtc stream page network endpoints first (HTTP `/api/streams`, `/api/webrtc?src=...`, WebSocket signaling); document exact paths and test against real go2rtc Windows binary.
- Add auth middleware in web dispatch before proxying; check `live.view` permission; CSRF for mutating methods; same-origin check; block `..`, absolute URLs, upstream method/path allowlist; rate/timeout limits; audit for PTZ already separate.
- Live page uses returned relative restream link (opens in same-origin page/tab or embedded video); MJPEG remains fallback and docs describe browser/network requirements (WebRTC UDP/TCP 8555 through Vigil? Since go2rtc bound loopback and client reaches Vigil port 8080, WebRTC media port still needs connectivity; unless proxied over TURN/WebSocket, direct media may fail remotely. Spike must determine; if direct media cannot traverse, document required UDP port or provide WebRTC over HTTPS reverse proxy; do not return a broken 127.0.0.1 link).
- Packaging: add pinned checksum `scripts/fetch_go2rtc.py` (or build option) and docs; do not fail when absent (MJPEG fallback).

- [ ] **Step 3: Verify**

Run: `pytest tests/web/test_restream_proxy.py tests/test_competitive_completion.py -q` → PASS.
Manual/e2e: with go2rtc binary present and server bound `0.0.0.0`/TLS proxy, log in from a second device, open live page restream relative URL, verify video/fallback; record result in `docs/benchmarks.md`/`docs/real-world-usage.md`. If WebRTC cannot work across the proxy topology, acceptance is: authenticated working HLS/MJPEG/WebRTC path from second device or explicit documented non-claim with MJPEG working; no misleading loopback link.

### Task 8: Windows service, installer options, clean-VM and packaging smoke

**Files:**
- Create: `src/vigil/service.py` (Windows service control handlers), `src/vigil/cli/service.py`, `scripts/installer_smoke.ps1` (manual clean-VM runbook)
- Modify: `src/vigil/cli/__init__.py`, `pyproject.toml` (extra `winservice = ["pywin32>=306; sys_platform == 'win32'"]`; verify PSF license), `packaging/vigil.spec`, `scripts/build_cpu.ps1`/`release_check.ps1`, `packaging/vigil.iss`, `scripts/release_check.ps1`, `deploy/install_linux.sh` (ffmpeg from Task 1), `docs/packaging.md`, `docs/platforms.md`
- Test: `tests/test_windows_service.py` (mock SCM), `tests/test_packaging_assets.py`, `tests/test_linux_deploy.py`

**Interfaces:**
- CLI: `vigil service install [--config PATH --data-dir PATH]`, `uninstall`, `start`, `stop`, `status`; on Windows registers/runs a service invoking `vigil serve` (or `vigil-cli.exe serve` in the frozen bundle) via `pywin32` service framework; exits non-zero with actionable message on non-Windows or missing pywin32.
- Installer task `"service"` (unchecked/optional? default checked for server install; document) installs and starts service after copying files; uninstall stops/removes service and preserves config/data.
- `scripts/release_check.ps1` extended to assert bundle includes `vigil-cli.exe`, `av`/PyAV media libs and ONNX Runtime/InsightFace packages (no weights), and that the service install path is present.

- [ ] **Step 1: Write failing tests**

- `test_service_cli_requires_windows`: on non-Windows returns exit 2 and clear message; on mocked Windows (monkeypatch platform/sys.modules pywin32) calls install with config/data args; invalid config path rejected before service registration.
- `test_installer_script_has_service_task_and_cleanup`: `packaging/vigil.iss` contains service task/icons and uninstall stop handling; `release_check.ps1` checks `vigil-cli.exe` and packaged media.
- `test_packaging_assets` assertion for PyAV/insightface package inclusion and no `*.onnx`/`.dat` weights in `dist/Vigil` (test scans build output if present, otherwise asserts build script filters/copies only packages).

- [ ] **Step 2: Implement**

- Implement `service.py` with `win32serviceutil.ServiceFramework` if available; avoid importing pywin32 on Linux/headless base; guard imports. Service account runs as LocalSystem or dedicated user with write access to chosen data dir; logs to `<data>/logs`; health check in `release_check`.
- Update installer script and build scripts; keep `PrivilegesRequired=lowest` for desktop install but service task requests elevation via existing `PrivilegesRequiredOverridesAllowed` or document admin requirement; sign/unsigned note remains until signing available (add docs for SignPath/free OSS signing application; do not block release on it).
- Ubuntu/Debian CI: extend `linux-headless` smoke to install ffmpeg (or use container) and verify a recorded segment codec is H.264 copy in Docker smoke script.

- [ ] **Step 3: Verify**

Run: `pytest tests/test_windows_service.py tests/test_packaging_assets.py tests/test_linux_deploy.py -q` → PASS.
Manual gate (record in `docs/releases/3.4.0.md`): clean Windows 11 VM → installer with service task → service starts at boot, `/api/health` reachable, add H.264 file camera via web UI, recording segment plays in browser; uninstall leaves data; capture screenshots/logs.

---

## Milestone 3 — v3.5 "Proven scale, decode and camera interoperability"

**Scope:** Real hardware decode path, RTSP-farm benchmarks, certified T1–T4 runs on reference hardware, physical ONVIF/PTZ compatibility, and provider matrix evidence.
**Estimate:** 6–9 person-weeks plus hardware/device access time.
**Exit gate:** Raw JSON reports published for T1/T2 1-hour and T3/T4 24-hour runs; at least two physical camera vendors work (discovery/profile/live/record/PTZ); `doctor` shows actual decode provider and CPU/GPU evidence; provider matrix documents tested vs unavailable honestly.

### Task 9: Real hardware-accelerated decode source

**Files:**
- Create: `src/vigil/video/ffmpeg_source.py`, `tests/video/test_ffmpeg_source.py`, `tools/decode_probe.py`
- Modify: `src/vigil/video/decode.py`, `src/vigil/video/source.py`, `src/vigil/video/manager.py`, `src/vigil/video/capture.py`, `src/vigil/config/models.py` (only if adding `hardware.decode_ffmpeg_args`), `src/vigil/diagnostics.py`, `docs/platforms.md`, `docs/benchmarks.md`
- Test: `tests/video/test_ffmpeg_source.py`, `tests/test_display_latency.py`/latency invariant tests, `tests/video/test_capture.py`

**Interfaces:**
- `FFmpegSource(FrameSource)`: opens FFmpeg with args for configured decode mode (`nvdec` → `-hwaccel cuda`/`-hwaccel_output_format cuda` + scale download or `-hwaccel cuda` output rawvideo handling per spike; `qsv` → `-hwaccel qsv`; `vaapi` → `-hwaccel vaapi -vaapi_device ...`; `d3d11va` → `-hwaccel d3d11va`; `videotoolbox` → `-hwaccel videotoolbox`; `none`/fallback → `-hwaccel none`), `-rtsp_transport tcp|udp`, `-i <source>`, `-an`, `-sn`, `-dn`, `-f rawvideo -pix_fmt bgr24 pipe:1`; reads fixed-size frames from stdout; `describe()` redacts credentials; `hardware_acceleration()` returns `{requested, actual, decoder, reason}` based on actual startup/ffmpeg stderr probe; stop terminates/waits/reaps child.
- `OpenCVSource` remains fallback when ffmpeg is unavailable or FFmpegSource fails to open; `source_factory`/`CameraSupervisor` selects FFmpegSource when a decode mode is requested and ffmpeg exists, otherwise OpenCVSource with honest status (and never claims hw decode when running software).
- State class/thread safety: stdout reader loop calls `self._display.put`/queues same as OpenCV; no blocking on display; frames `captured_at = time.monotonic()`, `wall_time = time.time()`; `Frame` shape validation; max frame bytes guard.

- [ ] **Step 1: Write failing tests**

- `test_ffmpeg_args_per_mode_and_credentials_redacted`: monkeypatch `subprocess.Popen` and fake stdout frames; assert args contain expected `-hwaccel ...`, `-rtsp_transport`, `-i` with source, and `describe()`/logs do not contain password; test each mode maps to expected flags (use actual verified flag mapping from spike; skip modes not compiled into test ffmpeg? Argument construction is deterministic).
- `test_ffmpeg_source_falls_back_when_process_exits`: fake Popen exits non-zero before frames; source reports `available=False`/actual software note; manager uses OpenCVSource fallback and diagnostics reports reason.
- `test_ffmpeg_source_reaps_process_on_close_and_stop`: fake process asserts terminate/kill/wait called; no zombie.
- `test_latency_invariants_hold_with_ffmpeg_source`: existing simulated harness/`tests/test_latency_invariant.py` and e2e display tests remain green; add a small e2e with ffmpeg reading a generated file if ffmpeg exists, assert display frame age bounded.

- [ ] **Step 2: Spike + implement**

- First run `ffmpeg -hwaccels` and a real camera/file probe on the reference Windows/NVIDIA host; determine which hwaccel path actually decodes raw frames efficiently (VAAPI/CUDA often need `hwdownload`/`hwupload` filters; FFmpeg can output BGR rawvideo after `-vf hwdownload,format=bgr24` or use `-hwaccel_output_format cuda` + scale_cuda; choose a verified command line for at least one hardware mode, e.g. `d3d11va` on Windows + `nvdec` if installed). Record exact working command and flags in the task branch; if a platform cannot output rawvideo without GPU copy back, measure and document.
- Implement `FFmpegSource` and selection/fallback; add `decode_probe.py` that opens a source, reads N frames, reports `requested`, parsed actual decoder from verbose stderr (`Using device ...`/`h264_cuvid`), frames/s, CPU usage; record in Diagnostics/doctor (short bounded probe or on-demand `vigil doctor --decode-probe`).
- Add config docs; do not force ffmpeg decode for all captures if CPU/GPU copy overhead is higher for small streams; default `hardware.decode = "auto"` policy must be measured and fall back honestly.

- [ ] **Step 3: Verify**

Run: `pytest tests/video/test_ffmpeg_source.py tests/test_latency_invariant.py tests/e2e/test_display.py -q` (Qt offscreen) → PASS.
On reference host: `python tools/decode_probe.py --source <1080p/4MP H.264 RTSP> --mode nvdec|qsv|d3d11va|vaapi` → hardware decoder reported with CPU utilization comparison; publish table in `docs/benchmarks.md`; if hardware unavailable, report `not_available` and keep software claim.

### Task 10: RTSP farm harness and T1–T4 scale evidence

**Files:**
- Create: `tools/rtsp_farm.py` (MediaMTX/FFmpeg launcher with generated 4MP H.264 streams, burned clock, clean shutdown), `tests/tools/test_rtsp_farm.py` (unit for command generation/report), maybe `scripts/fetch_mediamtx.py` (pinned SHA256 from official GitHub release; MIT? verify license before use; MediaMTX is MIT), `docs/reports/` (benchmark JSON/MD artifacts)
- Modify: `tools/soak_test.py`, `tools/scale_benchmark.py`, `docs/benchmarks.md`, `docs/development.md`, `.github/workflows/soak.yml` (optional self-hosted workflow inputs for RTSP farm)
- Test: `tests/test_competitive_tools.py`, `tests/test_soak_report.py` (new if split)

**Interfaces:**
- `rtsp_farm.py --cameras N --width 2688 --height 1520 --fps 15 --port 8554 --seconds S --json` starts `mediamtx` + N `ffmpeg -re -f lavfi -i testsrc2=... -c:v libx264 -preset ultrafast -tune zerolatency -f rtsp rtsp://127.0.0.1:8554/camNN` (or equivalent verified command) and waits; cleanup reaps all children.
- `soak_test.py --sources rtsp://...` (repeatable or `--rtsp-farm N`) runs real `AppContext` with RTSP sources and reports: segment count/max gap, recording bytes, write errors, dropped/stale inference frames, queue depths, CPU/RAM (steady-state), per-camera status, disk throughput, plus explicit `duration_s`/`resolution`/`fps` and "certification_run": duration ≥ 3600/86400.
- Acceptance command set added to docs for T1 (8 cam 1h + face), T2 (32 cam 1h, 8–16 analyzed), T3 (64 cam), T4 (128 cam) 24h soaks.

- [ ] **Step 1: Write failing/upgraded tests**

- Unit test `rtsp_farm` command builder for N cameras/bitrate/fps and validates no shell=True; cleanup kills children; test report includes certification fields and fails if duration < target for a certification flag.
- `test_soak_rejects_certification_under_1h`: evaluation marks non-certified run as `pass` only as smoke, never as T1; asserts explicit tier/metadata fields.
- Run → FAIL where tooling missing.

- [ ] **Step 2: Implement harness/evaluator and run gate campaigns**

- Implement farm and soak source support; ensure recording with ffmpeg copy works against real RTSP TCP streams, reconnect handling, segment continuity; use ffprobe/clock checks on sampled segments to confirm actual 4MP/15 fps H.264.
- Run T1: 8 cams, 2688×1520, H.264, 15 fps, 1 h, face analysis at 5 FPS on RTX 3050 reference (or documented equivalent); T2: 32 cams, 16 analyzed; T3/T4: 64/128 record-only + 16 analyzed, 24 h on reference server hardware. Fix defects found (bug tasks get a failing regression test derived from the report).
- Publish raw JSON plus summary table with hardware, OS, Python/dependency versions, exact commands, pass/fail, and any gaps in `docs/benchmarks.md` and a `docs/reports/YYYY-MM-DD-*.md`; include segment continuity and disk usage.

- [ ] **Step 3: Verify**

Run unit tests: `pytest tests/test_competitive_tools.py tests/tools/test_rtsp_farm.py -q` → PASS.
Run T1 overnight/1h; only mark `docs/benchmarks.md` tier "passed" when raw report attached; update `docs/real-world-usage.md` claims to match evidence. If a target fails, record failure + remediation; do not remove honesty caveats.

### Task 11: Physical ONVIF/PTZ interop and client hardening

**Files:**
- Modify: `src/vigil/onvif/client.py`, `src/vigil/onvif/soap.py`, `src/vigil/onvif/discovery.py`, `src/vigil/onvif/models.py`, `tests/onvif/test_client.py`, `tests/onvif/test_discovery.py`
- Create: `tools/onvif_probe.py` (CLI: discover/profiles/device info/get stream URI/PTZ test, redacts credentials, JSON output), `docs/camera-compatibility.md`
- Test: `tests/onvif/test_ws_security.py` (new), `tests/test_web_ui_flows.py` (ONVIF UI add flow), revert manual results in docs.

**Interfaces:**
- `OnvifClient` auth mode negotiation: HTTP Digest or WS-Security UsernameToken header (`<wsse:Security>` in SOAP), selectable/auto per device; XML escaping of username/password; preserve XPath/namespace handling without XXE; timeout/caps.
- WS-Discovery supports interface/bind address option and returns device service URLs with host from ProbeMatch (IPv4) with deduplication; handles multiple NICs.
- `PTZ` supports ContinuousMove/Stop, Absolute/RelativeMove, presets; UI lists profiles from discovery rather than requiring manual profile token for ONVIF sources; camera add-from-discovery stores credentials in vault and source as `onvif://...` with configurable stream profile; never stores plaintext password in TOML.

- [ ] **Step 1: Write failing tests**

- Fixture tests for WS-UsernameToken envelope (Digest/PBKDF? standard PasswordText is common; implement PasswordText with nonce/created), namespace prefixes/custom namespace handling, password escaping, missing auth failure message.
- `test_discovery_multi_interface_and_dedupe`: fake UDP responses; interface option passed; duplicates merged.
- `test_add_camera_from_discovery_uses_vault`: web POST stores credentials in vault, config source uses `vault`/`onvif` marker, GET doesn't leak password; audit recorded.

- [ ] **Step 2: Implement + physical test matrix**

- Implement auth negotiation, discovery interface option, probe CLI; improve error messages/reasons surfaced in web UI/doctor.
- Test with at least two physical camera vendors (e.g., Hikvision, Dahua, Axis, Reolink, Tapo; availability-dependent) for discovery, device info, profiles, stream URI, live/record, PTZ; document each model/firmware/result in `docs/camera-compatibility.md`; add vendor-required quirks if needed (path profile tokens, HTTP vs HTTPS, non-standard ports).
- Add manual checklist to `docs/development.md`.

- [ ] **Step 3: Verify**

Run: `pytest tests/onvif -q` → PASS.
Run `python tools/onvif_probe.py --discover` and `--host ... --profiles/--ptz` on the physical devices; publish results/matrix; screen-record or log success evidence.

### Task 12: Provider matrix CI and hardware evidence

**Files:**
- Modify: `.github/workflows/ci.yml` (new jobs: macOS arm64 CoreML/VideoToolbox smoke, Linux OpenVINO/ROCm availability smoke; Windows provider smoke), `tools/provider_smoke.py` (support `--synthetic-onnx` tiny model generated in-repo with no external weights? generate via `onnx` dev dependency or a tiny checked-in binary? Prefer generating with `onnx.helper` in a dev script at test time; add `onnx>=1.16` to dev extra), `docs/platforms.md`, `docs/benchmarks.md`
- Test: `tests/analysis/test_provider_availability.py` (fake session), existing `provider_smoke` tests; check no model weights committed.

**Interfaces:**
- `tools/provider_smoke.py --synthetic --json` builds a tiny ONNX graph (Add/MatMul) with onnx helper in temp dir and reports provider list + which provider ran + inference result; no model download.
- CI matrix jobs install platform-specific `onnxruntime` packages in isolated venvs because wheels conflict: default CPU, `onnxruntime-gpu`, `onnxruntime-directml`, `onnxruntime-openvino`+`openvino`; macOS arm64 `onnxruntime`; Linux `onnxruntime-rocm` (verify package/availability in 2026) or document unavailable.

- [ ] **Step 1: Write/extend tests & probes**

- Unit test synthetic model creation/inference on CPU (skips if onnxruntime unavailable in dev env; CI `test_providers` job installs it).
- Test provider report includes `requested`, `actual`, `ok`, `reason` for every provider; unavailable providers do not fail the whole smoke except the required CPU baseline.

- [ ] **Step 2: Implement CI jobs and publish table**

- Add macOS-14 (arm64) job: `pip install -e ".[dev,gui]"`, run non-GUI tests + `provider_smoke --synthetic` + optionally `decode_probe` with a generated H.264 fixture using `videotoolbox` (if hardware supports; report honest `not_available` if not). Windows job: install `onnxruntime-directml`/`onnxruntime-openvino` sequentially in isolated venvs and record results; CUDA job optional/self-hosted for real NVIDIA. Linux job: OpenVINO CPU/GPU availability (CPU guaranteed; GPU may be unavailable on hosted runners) — report actual providers.
- Keep CUDA real benchmark results from reference host manually recorded in `docs/benchmarks.md` (already have CPU/CUDA/DirectML/OpenVINO CPU); add CoreML/ROCm/TensorRT results when hardware exists; explicitly mark untested as untested.

- [ ] **Step 3: Verify**

Run CI matrix; `tools/provider_smoke.py --synthetic --json` outputs valid JSON on each job; docs table lists platform, package, provider actually used, date, hardware. No false "supported" claims for unavailable providers.

---

## Milestone 4 — v3.6 "Analytics depth, hardening and honest finishing"

**Scope:** Validated object detection + second detector, tracking + rules/zones editor UI, 2FA + residual web hardening, liveness decision, docs/demo/release closure.
**Estimate:** 6–9 person-weeks.
**Exit gate:** Object detection has a published accuracy/latency report and a second license-audited model or documented single-model limit; zone/rule editing works from web; TOTP available; liveness claim is either validated with a model or explicitly removed; final capability matrix + raw evidence + release notes.

### Task 13: Object detection validation, model breadth, and object tracking

**Files:**
- Modify: `src/vigil/analysis/objects.py`, `src/vigil/analysis/pipeline.py`, `src/vigil/model_manager.py`, `src/vigil/licenses.py`, `THIRD_PARTY_LICENSES.md`, `docs/models.md`, `docs/benchmarks.md`
- Create: `tools/object_benchmark.py`, `scripts/fetch_object_eval.py` (only for a license-audited, hash-pinned public evaluation set; no questionable dataset), `tests/analysis/test_object_benchmark.py`
- Test: `tests/analysis/test_objects_rules_competitive.py`, `tests/test_benchmark_tools.py`

**Interfaces:**
- `ObjectDetector` registry entries: keep audited `nanodet_plus_m_1_5x_416`; add a second audited permissive model only after verifying model + training-data license in a `LICENSES` audit row (`docs/models.md`), pinned SHA256/size, license notice, fetch gate. If no clean second model passes audit, do not add one; record limit.
- `tools/object_benchmark.py --images DIR --labels COCO_JSON --model ... --json`: reports person precision/recall@score, per-class counts, p50/p95 latency, device/provider, false positives on negatives; uses held-out images not used to choose thresholds.
- Pipeline object tracking: associate detections across frames using IoU/class (existing tracker or a small `ObjectTracker` in `objects.py`), record `object_track_id`/first-last seen flags into `EventRecord.detail` without schema break; object events deduped per track with cooldown; tests for track continuity across frames and ID switch limits.

- [ ] **Step 1: Write failing tests**

- `test_object_tracker_assigns_stable_ids_and_closes_tracks`: synthetic frames with moving boxes → same track id; disappearing > gap → closed; overlapping classes don't merge.
- `test_object_benchmark_report_schema_and_metrics`: tiny annotated images from generated/pointed fixture; report keys and metric math verified; run with a stub detector for deterministic numbers.
- `test_registry_rejects_unaudited_model`: adding a model without license/sha256 fails verify/fetch tests; existing NanoDet passes.

- [ ] **Step 2: Implement and measure**

- Implement tracking/dedupe; measure NanoDet-Plus accuracy/latency on a held-out camera-like set (at least 50 positive person images + negatives; license-safe), record report in `docs/reports/`; pick an evidence-based score threshold; update `docs/models.md` with measured numbers and limitations (night/IR/small faces not claimed).
- Audit potential second detector(s) licenses first; if accepted, add decoder/preprocess/registry/fetch/tests/docs and benchmark both on the same set; if none acceptable, stop at one model and document.

- [ ] **Step 3: Verify**

Run: `pytest tests/analysis/test_objects_rules_competitive.py tests/analysis/test_object_benchmark.py -q` → PASS.
Publish `docs/reports/object-benchmark-YYYY-MM-DD.json/md`; update `docs/benchmarks.md`.

### Task 14: Zone/rule editor UI and configuration CRUD

**Files:**
- Modify: `src/vigil/web/server.py`/`web/pages/cameras.py`, `src/vigil/web/static/app.js` (or new `zones.js`), `src/vigil/config/models.py` (RuleConfig validation completeness), `src/vigil/analysis/rules.py`, `src/vigil/web/static/sw.js`
- Create: `src/vigil/web/static/zones.js`, `tests/web/test_rules_ui.py`, `tests/browser/test_rules_ui.py`
- Test: `tests/config/test_competitive_config.py`, `tests/analysis/test_objects_rules_competitive.py`

**Interfaces:**
- APIs (permission `settings.edit`/cameras edit; audit):
  - `GET /api/cameras/<id>/zones` and `PUT /api/cameras/<id>/zones` (validates normalized polygon `[[x,y],...]` min 3, optional exclude/threshold; returns saved config version/validation).
  - `GET /api/rules`, `POST /api/rules`, `PATCH /api/rules/<name>`, `DELETE /api/rules/<name>` (validates against `VigilConfig`, preserves profiles/schedules/includes, writes via vault-aware `save_config`, augments config rebuild/reload).
- Snapshots or latest-frame JPEG endpoint (already `/api/cameras/<id>/snapshot.jpg`) used as underlay; `zones.js` canvas supports click-to-add polygon/line, drag points, delete, save; rules form includes kind/when/camera/zone/profile/actions/loiter_s/count_min/line.
- Config reload updates live `RuleEngine` without losing trackers; test full save/reload.

- [ ] **Step 1: Write failing tests**

- API CRUD round-trip tests: zones validate/reject self-intersecting/degenerate? (at least min 3 normalized points, rule kinds), preserve unrelated config sections/includes, RBAC/CSRF/audit, invalid rule returns 400 and leaves file unchanged.
- Rule engine live reload test with saved zone/rule.
- Playwright: draw polygon on canvas overlay, save, reload page shows polygon; create line/count rule, saved config validates.

- [ ] **Step 2: Implement**

- Add endpoints and canvas JS; CSS for controls per DESIGN (sharp corners, green accent only); update `_STATIC_FILES` and CSP; service-worker cache list.
- Update `RuleConfig` validation for action tokens/line/kinds if gaps found; make errors actionable.

- [ ] **Step 3: Verify**

Run: `pytest tests/web/test_rules_ui.py tests/config/test_competitive_config.py tests/analysis/test_objects_rules_competitive.py -q` → PASS.
Playwright rules UI test → PASS; `node --check src/vigil/web/static/zones.js`.

### Task 15: 2FA/TOTP, host-header hardening, and session management UI

**Files:**
- Modify: `src/vigil/storage/auth.py`, `src/vigil/storage/schema.py` (schema v7 migration; pre-migration backup), `src/vigil/config/models.py` (`AuthConfig.totp_enabled` or per-user), `src/vigil/web/server.py`, `src/vigil/web/pages/users.py`, `src/vigil/web/static/app.js`, `config.example.toml`, `docs/security-review.md`, `docs/development.md`
- Test: `tests/storage/test_auth_totp.py`, `tests/web/test_web_totp.py`, `tests/web/test_host_header.py`

**Interfaces:**
- TOTP implemented with stdlib `hmac`/`hashlib` (RFC 6238, SHA1, 30 s, 6 digits) or audited `pyotp` (MIT) if preferred; no new heavy dependency. Secret stored encrypted via the vault or SecretStore (never plaintext in DB) with an encrypted column; enrollment flow: admin/user can enable via UI → show secret/otpauth URI + QR optional (JS library not needed; show secret) → verify code → issue single-use recovery codes (hashed at rest). Login accepts `password + totp` (or second step) when enabled; rate limiting/lockout applies; tests for time window ±1, replay prevention (last_used_step).
- Schema v7 adds `user.totp_secret_enc`/`user.totp_enabled`/`user.totp_last_step` and recovery code table/columns; migration creates private pre-migration backup and upgrades from v6 in place.
- Host header hardening: `api.allowed_hosts` (list; empty default preserves current behavior for loopback? Define: when non-loopback `listen`, require Host in `allowed_hosts` or request Host matches listen host/IP; reject DNS-rebinding Host names with 400). Add tests; document reverse-proxy hostnames; update SECURITY/security-review residual note.

- [ ] **Step 1: Write failing tests**

- TOTP: `test_totp_rfc6238_vectors` (RFC test vectors), `test_totp_accepts_window_and_rejects_replay`, login flow with enabled/disabled/incorrect code/lockout; recovery code single-use; secrets not in logs/API.
- Schema migration: create v6 DB with user, run schema open/create, assert v7 migration + private pre-migration backup exists; existing users can log in without TOTP.
- Host header: request with `Host: evil.test` on non-loopback config → 400/403; allowed host passes; loopback setup unaffected; proxy headers `trust_proxy` behavior unchanged/tested.

- [ ] **Step 2: Implement**

- Add schema v7 columns/tables and migration helpers, encrypted TOTP secret via `secrets.py`/crypto helpers; update `AuthStore` methods; web login second step and UI enrollment/disable/recovery codes; audit events.
- Implement Host validation in `_VigilHTTPServer`/dispatch with `allowed_hosts` config; keep `/api/health` behavior documented; update docs/reverse proxy examples.
- Add user-edit UI for TOTP status and API key one-time display if not done in Task 5.

- [ ] **Step 3: Verify**

Run: `pytest tests/storage/test_auth_totp.py tests/web/test_web_totp.py tests/web/test_host_header.py tests/storage/test_schema.py -q` → PASS.
Run full suite; upgrade test from v3.2.0 DB fixture to v7; verify no plaintext TOTP secret in DB/logs (`grep`/test).

### Task 16: Liveness decision gate (validate model or remove the claim)

**Files:**
- Modify: `src/vigil/analysis/liveness.py`, `src/vigil/model_manager.py` (if model added), `src/vigil/config/models.py` (`LivenessConfig` limitation fields), `src/vigil/diagnostics.py`, `docs/models.md`, `docs/real-world-usage.md`, `docs/comparisons/README.md`, `THIRD_PARTY_LICENSES.md`
- Test: `tests/analysis/test_liveness.py` (new/expanded), `tests/test_web_models.py` if fetch entry added
- Create (only if model passes): `tools/liveness_validation.py`, model registry entry, pinned license/hash notice; else docs change only + tests asserting no claim.

**Decision gate:**
- Audit a candidate passive liveness ONNX model's code/model/dataset license for non-commercial-compatible use (project is non-profit), pin SHA256/size + license notice if accepted; validate on a held-out real vs spoof set (printed photo/phone screen) and publish FAR (spoof accepted) / FRR (live rejected) with hardware/test protocol; only then register/fetch/UI-enable.
- If no candidate passes license/validation, keep hook disabled and make docs/UI/diagnostics explicitly state "no anti-spoofing/liveness validated; optical spoofing possible"; remove any implied protection.

- [ ] **Step 1: Write failing/decision tests**

- If model accepted: `test_liveness_model_requires_acceptance_and_pinned_hash`, `test_liveness_threshold_behavior_and_rejection` with fake deterministic session; `tools/liveness_validation.py` report schema test.
- If rejected: `test_docs_and_diagnostics_do_not_claim_anti_spoofing`: assert docs phrasing and diagnostics status reason say unavailable/experimental; diagnostics liveness status reports unavailable when no model.

- [ ] **Step 2: Execute decision**

- Run validation script on a small controlled set (record all source images/license; results in `docs/reports/`), wire registry/fetch/UI/tests if pass; otherwise update docs/settings/UI messages and keep hook off.
- Add `liveness` status to web Diagnostics/doctor (available/unavailable, reason) and tests.

- [ ] **Step 3: Verify**

Run relevant liveness tests + full suite → PASS; publish report or non-claim in docs; update `docs/comparisons/README.md` to reflect reality.

### Task 17: Documentation truth pass, capability matrix, demos, and release closure

**Files:**
- Modify: `README.MD`, `docs/real-world-usage.md`, `docs/platforms.md`, `docs/packaging.md`, `docs/linux-server.md`, `docs/dependencies.md`, `docs/benchmarks.md`, `docs/comparisons/README.md`, `docs/competitive-plan.md` (link to this plan), `CHANGELOG.md`, `docs/releases/3.3.0.md`…`3.6.0.md`
- Create: `docs/capability-matrix.md` (per install path: Windows installer, Windows source, Docker default/extras, Linux installer, macOS experimental; features that actually work and required optional downloads), `docs/reports/` published evidence index
- Test: `tests/test_docs_consistency.py` (new: links exist, version parity, capability matrix mentions required defaults, no stale unsupported claims like "FFmpeg bundled" unless true).

**Content requirements:**
- At release time, every artifact statement matches reality: Docker default extras/ffmpeg, Windows bundle contents (packages vs weights), no model weights, service status, unsigned installer warning, browser codec support, WebRTC network requirements/limitations, ONVIF tested list, liveness claim state, provider matrix tested list.
- Update comparisons table honestly (e.g., hardware decode only if Task 9 passes; scale row cites T1–T4 report or "unverified" until done).
- Add 3–5 minute quickstart demo instructions with sample H.264 clip, screenshots refreshed (web UI pages), and a "known limitations" section.
- Add release notes per milestone with verification evidence, upgrade notes, and remaining external gates; update docs/development §8 to point to this plan and completed milestones.

- [ ] **Step 1: Write docs consistency test**

- Assert every relative Markdown link resolves (reuse/new checker), version strings match `pyproject.toml`, key docs contain required limitations, `docs/capability-matrix.md` exists and lists install paths, and any feature marked "verified" has a report reference/link.
- Assert no `TODO`/`TBD`/"placeholder" in user-facing feature docs except historical plans.

- [ ] **Step 2: Write docs + release notes**

- Update all listed files based on completed milestone evidence; remove claims that failed gates; explicitly mark unverified items.
- Record actual commands/outputs used for verification in release notes.

- [ ] **Step 3: Verify**

Run: `pytest tests/test_docs_consistency.py -q` → PASS; run full test suite, `scripts/license_check.py`, SBOM generation, benchmark smoke; archive reports and artifacts.

---

## Sequencing, estimates, and release gates

| Milestone | Tasks | Scope summary | Est. effort (1 dev) | Release gate |
|---|---|---|---:|---|
| v3.3 Batteries-included NVR | 1–4 | Media stack in all artifacts; model manager in web+frozen CLI; stream-copy gated motion/event; browser E2E CI | 4–6 pw | Fresh Docker + Windows artifacts record H.264 copy and pass Playwright playback/export; `doctor` honest |
| v3.4 Usable UI + remote | 5–8 | Web UI forms/camera edit/ONVIF add/people/users/notifications/settings/models; playback polish + overlays; authenticated restream proxy; Windows service + clean VM | 7–10 pw | Non-expert browser workflow; remote authenticated restream works (or honest fallback); clean-VM service boot test recorded |
| v3.5 Proven scale + interop | 9–12 | Real ffmpeg hw-decode path + probe; MediaMTX RTSP farm; T1/T2 1h + T3/T4 24h reports; physical ONVIF/PTZ matrix; provider CI matrix | 6–9 pw + hardware access | Published raw T1–T4 reports; two physical camera vendors verified; hardware decode evidence or explicit non-claim; CI provider matrix green |
| v3.6 Analytics + hardening + closure | 13–17 | Object accuracy benchmark/tracking/second audited model or limit; zones/rules editor; TOTP/host hardening; liveness decision; capability matrix + docs/release closure | 6–9 pw | Published object benchmark; zone/rule UI E2E; schema v7 migration/TOTP tests; liveness decision recorded; docs consistency test |
| **Total** | **1–17** | | **23–34 pw** (≈5–7 months solo; 2–3 months with 2–3 contributors and hardware/device access) | |

**Suggested ordering constraints:**
- Task 1 and Task 3 before Task 4 (browser tests require playable H.264 output and bundled media).
- Task 2 depends on Task 1's artifact build changes (PyInstaller spec/CLI entry).
- Task 5 before Task 6/14 (page extraction/base forms first).
- Task 7 depends on Task 1/2 (go2rtc binary presence optional; auth proxy independent of Task 1 except bundling).
- Task 9 before Task 10 (hardware decode should be in place for T1/T2 CPU targets).
- Task 10 and Task 11 before claiming scale/ONVIF; Task 12 independent (can run in parallel).
- Task 16 before final docs/comparisons; Task 17 last for each release (usable incrementally).

**Explicit non-goals / do not build in this plan:**
- Enterprise multi-site failover, access-control convergence, cloud/SaaS, paid tiers, camera hardware, native iOS/Android apps, semantic search/LPR/audio analytics, ONVIF events/autotracking, Home Assistant add-on, `.deb`/`.rpm` (all P2 or never; keep the MIT local-first product focused).
- Bundling model weights or NVIDIA CUDA/cuDNN DLLs; GPL FFmpeg/libx264.

**Evidence discipline:** Every release note and `docs/benchmarks.md` update must link raw JSON/log artifacts and exact commands/hardware; if a gate cannot be run (no hardware/camera), the plan item stays open and the public claim remains qualified.
