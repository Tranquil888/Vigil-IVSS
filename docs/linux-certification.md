# Linux release certification

Date: 2026-12-23
Code baseline certified: `bcfdc2f`
Security hardening release verified: tag `v2.1.0`
Security review report: `docs/security-review.md`
Plan/spec: Linux headless/server plan and design under `docs/superpowers/`

## Verdict

**Pass — headless CPU Linux server release certified** for Ubuntu 22.04/24.04/26.04
and Debian 12/13 on amd64, with arm64 packaging/smoke verified and native arm64
CI configured. The v2.1.0 security hardening update was re-verified across the
full five-distro matrix, real systemd, and Linux GUI runs. Hardware-specific
qualification boundaries are listed at the end.

## Verified environment

- Windows 11 host running Docker Desktop 26.0.0 with Linux containers.
- Container images: `debian:bookworm-slim`, `debian:trixie-slim`,
  `ubuntu:22.04`, `ubuntu:24.04`, `ubuntu:26.04` (explicit `linux/amd64`).
- Additional arm64 smoke: `python:3.12-slim-bookworm` under
  `--platform linux/arm64` emulation.
- Optional GUI check: `ubuntu:24.04` with `[gui,dev]` and Xvfb.
- Windows regression environment: `dlib-env`, CPython 3.9 with dlib 20.0.0.

## amd64 matrix on the certified commit

Each image installed the base project into a fresh venv with `.[dev]`
(no PySide6, no dlib), ran the full non-GUI pytest suite including e2e,
asserted no Qt module was installed/imported, and ran the CLI/server smoke
script (config validate, missing-`gui` error, doctor JSON, people photo
import without models, people list with interspersed common options, events
export, and `vigil serve` with SIGHUP reload + SIGTERM exit 0 and log checks).

| Distro | Python | glibc | Pytest result | CLI/server smoke |
|---|---:|---:|---|---|
| Debian 12 bookworm | 3.11 | 2.36 | 267 passed, 5 skipped | passed |
| Debian 13 trixie | 3.13 | 2.41 | 267 passed, 5 skipped | passed |
| Ubuntu 22.04 | 3.10 | 2.35 | 267 passed, 5 skipped | passed |
| Ubuntu 24.04 | 3.12 | 2.39 | 267 passed, 5 skipped | passed |
| Ubuntu 26.04 | 3.14 | 2.43 | 267 passed, 5 skipped | passed |

The five skips are expected in a headless/dlib-less container: three
`dlib`-only probe tests, one model-file test, and the e2e display test that
requires PySide6.

## v2.1.0 security hardening re-verification

The security changes described in `docs/security-review.md` were verified on
the release commit/tag:

- Fresh `[dev]` installations on all five amd64 images ran the complete non-GUI
  suite including the new POSIX permission, SQLite sidecar, installer/unit,
  secret, redaction, archive/dataset/model download, CSV, photo-limit, and
  frame-limit tests: `304 passed, 5 skipped` on every image.
- Windows non-e2e: `343 passed, 3 skipped, 13 deselected` (three POSIX-only
  tests skipped); e2e: `13 passed`.
- Ubuntu 24.04 GUI with PySide6 6.12.1: `tests/gui` passed `47 passed`
  offscreen and `47 passed` under `xvfb-run` with the X11 `xcb` platform.
- A privileged Ubuntu 24.04 systemd container installed with
  `deploy/install_linux.sh --skip-dlib --skip-models` verified:
  - the installer rejected a group-writable checkout before installing;
  - `/opt/vigil` and its venv stayed `root:vigil` and non-writable to `vigil`;
  - `/etc/vigil` was `root:vigil 0750`, config `root:vigil 0640`;
  - `systemd-analyze verify` and runtime `systemctl show` confirmed
    `UMask=0077`, empty capability/ambient sets, kernel/control-group/clock/
    hostname protection, `RestrictSUIDSGID`, `RestrictNamespaces`,
    `LockPersonality`, and `NoNewPrivileges`;
  - the service started, processed a sample video into a motion event,
    reloaded on SIGHUP, stored a secret as `vigil`, created and deleted a
    person/photo, then stopped and disabled cleanly;
  - runtime `/var/lib/vigil`, `logs`, `people`, and `snapshots` were `0700`
    (`vigil:vigil`); the database, logs, secrets key/store, photos, and
    avatars were `0600`.
- The baseline dlib build, RTSP ingest, and arm64 verification above were
  recorded on `bcfdc2f`; the v2.1.0 changes were code-reviewed, covered by the
  five-distro suites, and exercised through systemd video motion ingest, GUI
  Xvfb/xcb, and installer/lifecycle tests.

## systemd end-to-end (Ubuntu 24.04, real systemd PID 1)

Ran inside a privileged systemd container:

- `deploy/install_linux.sh --skip-dlib --skip-models` installed the headless
  package, created user/group `vigil`, installed the unit and config, and
  printed service-user instructions.
- `systemd-analyze verify /etc/systemd/system/vigil.service` passed.
- Configured a real sample video file as a camera; `systemctl enable --now
  vigil` reached `active (running)` as user `vigil` under the hardened unit
  (`ProtectSystem=strict`, `ProtectHome=read-only`, `StateDirectory=vigil`,
  `ConfigurationDirectory=vigil`, `PrivateTmp=yes`, `NoNewPrivileges=yes`).
- `systemctl reload vigil` sent SIGHUP and the service stayed active; logs
  contained `server.started` and `server.reloaded`.
- Motion detection processed the video and wrote an event to
  `/var/lib/vigil/vigil.db`; `vigil doctor --json` (as `vigil`) reported
  Linux, one camera, and `events: 1`.
- Service-user management created `people`/photo files and `secrets.json` /
  `secrets.key` owned by `vigil:vigil` with secrets mode `0600`; config
  remained `root:vigil 0640`; `/etc/vigil` was `root:vigil 0750`.
- `systemctl stop vigil` and `disable` completed; service was inactive.

## dlib CPU build (Ubuntu 24.04 amd64)

Built `dlib==20.0.1` from source with `DLIB_NO_GUI_SUPPORT=ON` and apt
toolchain (`build-essential`, `cmake`, `libopenblas-dev`, `liblapack-dev`,
`python3-dev`). Imported through `DlibBackend` with no model files:
`status.available` was true and detector fell back to `dlib_hog`.

## GUI on Linux (Ubuntu 24.04 amd64)

Installed `.[gui,dev]` with PySide6 6.12.1 and system Qt runtime libraries.
`tests/gui` passed both ways:

- `QT_QPA_PLATFORM=offscreen`: 46 passed
- Under `xvfb-run` with the X11 `xcb` platform: 46 passed

## RTSP ingest (Ubuntu 24.04 amd64)

Ran `bluenviron/mediamtx` v1.23.0 and an FFmpeg publisher looping a real
1080x1080 H.264 sample clip to `rtsp://.../front`. Vigil `serve` opened the
RTSP source through OpenCV/FFmpeg, decoded frames, ran motion detection, and
wrote an event (`events: 1`); `doctor` reported the camera configured and
running. CLI `config validate` and `doctor --json` passed.

## arm64

- Wheel resolution verified for all distributions/Python targets in the spec
  (headless and GUI extras).
- Runtime smoke passed under `--platform linux/arm64` emulation on Debian
  bookworm Python 3.12: installed aarch64 wheels for opencv-headless 4.14.0,
  numpy 2.5.5, cryptography 51.0.1, etc.; ran `config validate`,
  `doctor --json`, `people add --photo`/`list`, and `serve` with HUP/TERM
  lifecycle. Output: `ARM64-SMOKE-OK`.
- Full non-GUI pytest on native arm64 is configured as the
  `linux-headless-arm64` CI job; local QEMU full-suite emulation exceeded a
  10-minute timeout and was not used as release evidence.

## Windows regression

- Non-e2e: `307 passed, 1 skipped` (the skip is the POSIX-only file-mode test).
- E2E: `13 passed`.
- Desktop `vigil-gui` / `python -m vigil.app` path unchanged; missing `[gui]`
  now prints a clear error and exits 2.

## Qualification boundaries (not failures)

- **Physical USB/V4L2 camera:** no Linux USB camera was available in the
  container host. RTSP was verified with a real local RTSP server and video;
  V4L2 access is covered by the unit's `SupplementaryGroups=video` and the
  absence of `PrivateDevices`.
- **CUDA dlib on Linux:** only CPU dlib was compiled and tested. Conda-forge
  CUDA builds were verified to exist for the target Python versions during
  research, but no NVIDIA GPU was available for runtime qualification.
- **Linux desktop input/Wayland:** GUI was tested offscreen and under Xvfb
  xcb; physical monitor/Wayland input was not available.
- **GitHub-hosted CI:** the workflow is committed and locally equivalent
  checks passed. The v2.1.0 push triggers the remote Actions run; this local
  verification does not wait for that hosted run.

## Reproduce

The reproducible steps live in `.github/workflows/ci.yml` (`linux-headless`,
`linux-headless-arm64`, `linux-dlib`, `linux-gui`). Locally on Windows with
Docker Desktop:

```powershell
docker run --rm --platform linux/amd64 -v "${PWD}:/src:ro" `
  ubuntu:24.04 bash -lc "
    apt-get update &&
    DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends ca-certificates python3 python3-venv python3-pip &&
    cp -a /src/src /src/tests /src/scripts /src/tools /src/packaging /src/deploy /src/docs /src/.github /tmp/src/ &&
    cp /src/pyproject.toml /src/README.MD /src/config.example.toml /tmp/src/ &&
    python3 -m venv /tmp/venv &&
    /tmp/venv/bin/python -m pip install '/tmp/src[dev]' &&
    cd /tmp/src && QT_QPA_PLATFORM=offscreen /tmp/venv/bin/python -m pytest -q --ignore=tests/gui
  "
```

See `docs/linux-server.md` for install, systemd, CLI, secrets, and optional
GUI instructions.
