# Dependencies and compatibility policy

Vigil keeps the headless server and core pipeline small. Optional subsystems
load lazily and report an explicit status when their package, model or provider
is missing; they never crash the process and never silently claim a provider.

## Supported Python and platforms

- Python **3.12, 3.13 and 3.14** (3.12 is the CI floor). Python 3.9/3.10 are
  end-of-life and no longer supported; Vigil 2.3.0 is the last release that
  advertised 3.9.
- Windows 10/11 x64, Linux x86_64 and Linux arm64 (headless server / Docker).
  macOS is experimental/community-supported.
- PySide6 6.12 requires Python >=3.10; current `insightface` requires >=3.10;
  PyAV 19 requires >=3.12, which is why the project floor is 3.12.

## Extras

| Extra | Packages | Notes |
|---|---|---|
| base | opencv-python-headless, numpy, pydantic, SQLAlchemy, tomlkit, psutil, cryptography>=50,<52 | Headless server/CLI/core pipeline. No Qt. cryptography is pinned above audited-vulnerable releases (PYSEC-2026-3552/3553/3554, GHSA-537c-gmf6-5ccf). |
| `server` | none | Local web/API uses the Python standard library (`http.server`, `ssl`, `smtplib`, `urllib`, `hashlib.scrypt`). |
| `record` | `av>=12` (Python >=3.12) | Optional PyAV stream-copy path; system FFmpeg and OpenCV fallback are detected at runtime. |
| `gui` | `PySide6-Essentials>=6.7,<6.13` | Dynamic Qt LGPLv3; kept out of base/dev installs. |
| `dlib` | `dlib>=19.24` | Often installed separately because wheel availability varies. |
| `insightface` | `insightface>=0.7.3,<3`, `onnxruntime>=1.16` | Optional SCRFD/ArcFace backend. Model weights are user-fetched and non-commercial research only. |
| `onnx` | `onnxruntime>=1.16` | Optional object/liveness model inference. Provider-specific wheels: `onnxruntime-gpu` (CUDA), `onnxruntime-openvino` + `openvino` (OpenVINO; native libs auto-discovered on Windows), `onnxruntime-directml` (DirectML). |
| `mqtt` | `paho-mqtt>=2.0` | Optional MQTT/Home Assistant notification channel; missing package reports unavailable with a clear reason. |
| `dev` | pytest, pytest-cov, pyinstaller, alembic, pip-audit, cyclonedx-bom, onnx | Development/packaging only, never bundled at runtime (onnx builds synthetic provider-smoke graphs). |
| `winservice` | `pywin32>=306` (Windows only) | Optional Windows service wrapper (`vigil service ...`); reverse-engineer/pywin32 PSF-2.0. |
| `browsertest` | `playwright>=1.40` | Development/test only: browser E2E and visual screenshots; never bundled at runtime. |

## Pinning and the version matrix

`constraints/recommended.txt` is the tested baseline; `constraints/min.txt`
holds lower bounds for the CI matrix. CI exercises:

- Python 3.12, 3.13 and 3.14 on Windows and Linux.
- Minimum and current OpenCV/NumPy/Pydantic/SQLAlchemy/tomlkit combinations.
- Headless Linux jobs assert Qt is not importable and run non-GUI tests;
  Windows `cpu-tests` runs the full suite (including offscreen GUI tests) and
  `linux-gui` runs GUI tests with Qt libraries installed.
- The Docker image installs Debian's `ffmpeg` package and defaults
  `VIGIL_EXTRAS` to `[record,onnx,mqtt]` (PyAV, ONNX Runtime, paho-mqtt), so a
  fresh container records browser-playable H.264 stream copy, not `mp4v`.
- `deploy/install_linux.sh` installs `ffmpeg` with its apt prerequisites and
  installs `.[record,onnx,mqtt]` in the service venv (plus the optional
  `insightface` extra when its license is accepted). The Windows 3.3.2 release
  bundle was built from `.[dev,record,onnx,mqtt,gui,insightface,browsertest,winservice]`
  plus locally built CPU `dlib==20.0.1`: it ships PyAV, ONNX Runtime, the Python
  InsightFace package, CPU dlib and pywin32 alongside `Vigil.exe`/
  `vigil-cli.exe`, with no model weights. The optional InsightFace/
  scikit-image developer chain currently pulls Pillow 13.0.0, which
  `pip-audit` flags as CVE-2026-137940 with no fixed release available; the
  shipped PyInstaller bundle explicitly excludes `PIL` (enforced by
  `release_check.ps1`), and core/default Docker/Linux extras do not require
  Pillow.
- Lower-bound `constraints/min.txt` job on Python 3.12; recommended
  `constraints/recommended.txt` on the Windows 3.12-3.14 matrix.
- Optional InsightFace CPU smoke with the verified compact pack.

Do not add unbounded upper limits to core libraries without a compatibility
test. Every optional dependency must degrade visibly:

- missing dlib/InsightFace/ONNX Runtime: recognition or detection disabled with
  a reason in Diagnostics and `vigil doctor`;
- missing PyAV and FFmpeg: recording reports an explicit backend status and
  uses the OpenCV re-encode fallback when available. That fallback writes
  `mp4v`, which Chromium/Firefox often cannot play; Diagnostics/doctor warns
  explicitly. `record.ffmpeg_bin` selects an explicit literal binary path;
  otherwise resolution is `VIGIL_FFMPEG`, a frozen bundle's `ffmpeg`, then
  `PATH`.
- missing CUDA/cuDNN: CPU/fallback provider reported honestly.

## Distribution and licenses

See [THIRD_PARTY_LICENSES.md](../THIRD_PARTY_LICENSES.md) and run
`python scripts/license_check.py`. Release builds must include the license
bundle and `python scripts/generate_sbom.py` output. No model weights, GPL
FFmpeg/libx264 builds, or unverified CUDA/cuDNN redistributables are shipped by
default.
