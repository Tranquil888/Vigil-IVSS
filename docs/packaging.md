# Packaging

Vigil ships as a PyInstaller one-directory bundle. The executable is
`dist\Vigil\Vigil.exe`; the `_internal` folder next to it must travel with
it. Models are not bundled.

## Build

```powershell
# Core build (PyAV/ONNX Runtime/PySide6 when present)
python -m pip install -e ".[gui,dev,record,onnx,mqtt]"
# Face-capable release bundle (also ships the Python InsightFace package;
# still no model weights)
python -m pip install -e ".[gui,dev,record,onnx,mqtt,insightface,winservice]"
.\scripts\build_cpu.ps1
```

The bundle includes `Vigil.exe`, `vigil-cli.exe` (headless CLI: `serve`,
`doctor`, `models`, `config`, ...), PyAV, ONNX Runtime and PySide6 packages
when installed in the build environment, and no model weights. If the build
environment has `insightface` installed (the model-license opt-in path) it is
collected too; users still fetch packs with explicit license acceptance from
the Models page or `vigil models fetch`. The 3.3.2 release bundle also
collected `pywin32` from the `winservice` extra and CPU `dlib==20.0.1`.
`PIL`/Pillow is explicitly excluded from the PyInstaller bundle (the
InsightFace dependency chain pulls Pillow 13.0.0, advisory CVE-2026-137940
with no fixed release); `release_check.ps1` enforces that no `PIL` directory is
present. Core/default Docker/Linux extras do not install Pillow.

For a CUDA bundle build (no NVIDIA runtime DLLs are copied unless you
explicitly opt in):

```powershell
.\scripts\build_cuda.ps1
# Optional, only after verifying redistribution terms:
.\scripts\build_cuda.ps1 -BundleCudaRuntime
```

Both scripts run `packaging/vigil.spec`. `build_cuda.ps1` calls
`build_cpu.ps1` and leaves CUDA/cuDNN DLLs out by default so the user can
install a matching system runtime. With `-BundleCudaRuntime`, it copies
`cudnn64_9.dll`, `cudart64_12.dll`, and `cublasLt64_12.dll` from `CUDA_PATH`,
`CUDA_HOME` or a conda environment into `dist\Vigil\_internal` after verifying
a valid NVIDIA Authenticode signature, records their SHA256 hashes in
`cuda-dlls.sha256`, and warns (does not fail) when one is missing. Setting
`VIGIL_BUNDLE_CUDA=1` selects the same spec-time opt-in path. Do not
redistribute NVIDIA DLLs without clearance from NVIDIA's terms.

## Portable zip

```powershell
.\scripts\build_portable.ps1 -Version 3.3.2 -Force
```

The script wraps the whole `dist\Vigil` folder, not only the executable, in
`dist\Vigil-portable-3.3.2.zip` and writes a `.sha256` file next to it. The zip
keeps the `Vigil` folder as its root.

## Installer

```powershell
winget install JRSoftware.InnoSetup
.\scripts\build_installer.ps1 -Version 3.3.2
```

`packaging\vigil.iss` installs the bundle under `{autopf}\Vigil`, adds a Start
menu entry (`Vigil`) plus **Vigil (Web UI + Desktop)** (`Vigil.exe --web`),
and offers an optional desktop shortcut and Windows service task. The script searches the
usual Inno Setup locations, fails with instructions when `iscc.exe` is absent,
and never downloads the compiler itself. The output is
`dist\installer\Vigil-3.3.2-setup.exe` plus a `.sha256` file.

## Release check

```powershell
.\scripts\release_check.ps1 -ModelsDir "$env:LOCALAPPDATA\Vigil\models"
```

The check verifies the executable, the bundle size, the portable zip, the
installer, an isolated offscreen start, a clean stderr, the absence of
`app.unhandled` in the run log, and, when `-ModelsDir` is given, that the
frozen app selected the CNN backend on CUDA.

The spec:

- Builds one directory (`COLLECT`), not a one-file archive.
- Uses `packaging/entry.py` as the GUI script and `packaging/cli_entry.py` as
  the console `vigil-cli.exe` companion, with `src` as the import path.
- Collects `vigil`, `cv2`, `sqlalchemy`, `pydantic`, `tomlkit`, `psutil`, and
  `cryptography`; collects `av` (PyAV) when the record extra is installed.
- Collects `dlib` only when it imports in the build environment.
- Collects optional `insightface` and `onnxruntime` packages when the build
  interpreter has them installed; absent packages still build in dlib/motion
  mode.
- Bundles the checkmark, emblem and wordmark PNGs under `vigil/gui/resources`
  and embeds `vigil.ico` in the executables.
- Bundles the three CUDA DLLs only after validating an NVIDIA Authenticode
  signature, records their SHA256 hashes in `cuda-dlls.sha256` in the bundle,
  and only when `-BundleCudaRuntime` / `VIGIL_BUNDLE_CUDA=1` is explicitly set.
- Removes ICU DLLs that come from the conda prefix. A conda `icuuc.dll`
  can shadow the ICU that a newer Qt links, and that collision ends in
  `0xc0000139` before the first window appears. ICU files shipped inside
  PySide6 under their own versioned names are kept.
- Disables the console window (`console=False`).
- Excludes `tkinter`, `legacy`, `tests`, and `PIL`/Pillow.

## v3.3.2 local build result (26 December 2026)

Built with Python 3.12.10, PyInstaller 6.22.3, PySide6 6.12.1, PyAV 19.1.0,
onnxruntime 1.32.0 (CPU; model weights still user-fetched), InsightFace 2.2
Python package, **CPU dlib 20.0.1**, OpenCV 5.1.0.95, cryptography 51.0.1,
pywin32 312 and Playwright 1.66.1. The build environment used
`.[dev,record,onnx,mqtt,gui,insightface,browsertest,winservice]` plus
`dlib==20.0.1`. PyInstaller explicitly excludes `PIL`/Pillow. The new
`vigil.ico` is embedded in both executables and Inno Setup; `vigil_emblem.png`
and `vigil_wordmark.png` ship under `vigil/gui/resources`, and the new web
emblem/wordmark/PWA icons ship under `vigil/web/static`.

- `dist\Vigil` one-directory bundle: **580.3 MB**, with `Vigil.exe` and
  `vigil-cli.exe` each 27.5 MB. Contains PyAV, ONNX Runtime, InsightFace,
  CPU dlib and pywin32 packages; **no** `PIL`/Pillow and **0** `.onnx`/`.dat`
  model weights.
- `vigil-cli.exe --version` -> `Vigil 3.3.2`; frozen `Vigil.exe` with an
  isolated setup config starts offscreen, serves `/api/health`
  `{"ok":true,"version":"3.3.2"}` and `/login` 200.
- `dist\Vigil-portable-3.3.2.zip`: **250.1 MB**, SHA256
  `E7B086A3834C381F49EFF3F014D0791C2BC68C00052766FD1E97C161709E6044`.
- `dist\installer\Vigil-3.3.2-setup.exe` (Inno Setup 6): **177.2 MB**,
  SHA256 `44D1F94EAD66A199F881CFC3B4D583C71B47F1CA5224BC67389A358CA25AA09E`.
- `scripts\release_check.ps1` passed bundle executable, console CLI, PyAV,
  recursive ONNX Runtime, no model weights, no bundled Pillow, bundle size,
  portable zip, installer, isolated offscreen start (alive after 8 s), clean
  stderr, run log existence and no `app.unhandled` log entry.
- `dist\Vigil-3.3.2-source.zip` (plus `.sha256`) generated from the annotated
  `v3.3.2` git tag; `dist\vigil.sbom.cdx.json` regenerated (CycloneDX 1.5).
- Full test suite: **789 passed, 4 skipped** (1 no-CUDA HOG probe + 3 POSIX
  file-mode tests); browser suite **3 passed**; license check **22 components /
  7 model notices**; JS syntax checks pass. The full developer environment's
  `pip-audit --strict` still reports Pillow 13.0.0 `CVE-2026-137940` (optional
  InsightFace/scikit-image chain, no fixed release) and no other advisories;
  the shipped bundle does not contain `PIL`.

Clean-VM install/click-through/service boot and code signing remain manual
verification steps; the installer is unsigned. Local Docker remains
unavailable on this host (daemon named-pipe `Internal Server Error`); CI
buildx covers amd64/arm64.

## v3.3.1 local build result (25 December 2026)

Built with Python 3.12.10, PyInstaller 6.22.3, PySide6 6.12.1, PyAV 19.1.0,
onnxruntime 1.32.0 (CPU; model weights still user-fetched), InsightFace 2.2
Python package, **CPU dlib 20.0.1** (built locally from source), OpenCV
5.1.0.95, cryptography 51.0.1, pywin32 312 and Playwright 1.66.1. The build
environment used
`.[dev,record,onnx,mqtt,gui,insightface,browsertest,winservice]` plus
`dlib==20.0.1`. PyInstaller explicitly excludes `PIL`/Pillow.

- `dist\Vigil` one-directory bundle: **578.2 MB**, with `Vigil.exe` and
  `vigil-cli.exe` each 27.4 MB. Contains PyAV, ONNX Runtime, InsightFace,
  CPU dlib and pywin32 packages; **no** `PIL`/Pillow and **0** `.onnx`/`.dat`
  model weights.
- `vigil-cli.exe --version` -> `Vigil 3.3.1`; `vigil-cli.exe doctor --json`
  exits 0 with `pyav_available: true` and `dlib_hog` available; frozen
  `Vigil.exe` with an isolated setup config starts offscreen, serves
  `/api/health` `{"ok":true,"version":"3.3.1"}` and `/login` 200.
- `dist\Vigil-portable-3.3.1.zip`: **247.9 MB**, SHA256
  `C2CAB7A433330FFD6EC5DDC3A3E17D8F0C5D6F9CA005E5D9C21DAFB45BADACDA`.
- `dist\installer\Vigil-3.3.1-setup.exe` (Inno Setup 6.7.3): **174.9 MB**,
  SHA256 `EE5DBEA00A4F1FF2F3699012EEE41AE04B1AF6511EA7CCAECF01CD68828410CF`.
- `scripts\release_check.ps1` passed bundle executable, console CLI, PyAV,
  recursive ONNX Runtime, no model weights, no bundled Pillow, bundle size,
  portable zip, installer, isolated offscreen start (alive after 8 s), clean
  stderr, run log existence and no `app.unhandled` log entry.
- `dist\Vigil-3.3.1-source.zip` (plus `.sha256`) generated from the annotated
  `v3.3.1` git tag; `dist\vigil.sbom.cdx.json` regenerated (CycloneDX 1.5).
- Full test suite: **786 passed, 4 skipped** (1 no-CUDA HOG probe + 3 POSIX
  file-mode tests); license check **22 components / 7 model notices**; browser
  E2E and visual review passed. The full developer environment's
  `pip-audit --strict` still reports Pillow 13.0.0 `CVE-2026-137940` (optional
  InsightFace/scikit-image chain, no fixed release) and no other advisories;
  the shipped bundle does not contain `PIL`.
- Real go2rtc v1.11.0 was fetched/verified, its stream page loaded through
  Vigil's proxy, and `/restream/front/api/ws?src=front` returned
  `101 Switching Protocols` and relayed signaling JSON.

Clean-VM install/click-through/service boot and code signing remain manual
verification steps; the installer is unsigned. Local Docker remains
unavailable on this host (daemon named-pipe `Internal Server Error`); CI
buildx covers amd64/arm64.

## v3.3.0 local build result (25 December 2026)

Built with clean Python 3.12.10, PyInstaller 6.22.3, PySide6 6.12.1, PyAV
19.1.0, onnxruntime 1.32.0 (CPU; model weights still user-fetched), InsightFace
2.2 Python package, OpenCV 5.1.0.95, cryptography 51.0.1, pywin32 312 and
Playwright 1.66.1. The build environment used
`.[dev,record,onnx,mqtt,gui,insightface,browsertest,winservice]`. No dlib/CUDA
DLLs were present.

- `dist\Vigil` one-directory bundle: **584.4 MB**, with `Vigil.exe` and
  `vigil-cli.exe` each 28.0 MB. Contains PyAV, ONNX Runtime, InsightFace and
  pywin32 packages; contains **0** `.onnx`/`.dat` model weights.
- `vigil-cli.exe --version` -> `Vigil 3.3.0`; `vigil-cli.exe doctor --json`
  exits 0 with `pyav_available: true`.
- `dist\Vigil-portable-3.3.0.zip`: **252.8 MB**, SHA256
  `D9BD78BBF2C3E00C80B25ABF8BB430C43613365CB80BB90DBE6B6E98433A3250`.
- `dist\installer\Vigil-3.3.0-setup.exe` (Inno Setup 6.7.3): **177.6 MB**,
  SHA256 `6ABD0EEBAFE5E0DBE19857EF09CEE356328ACAB70E77B168F3DA89195751A304`.
- `scripts\release_check.ps1` passed bundle executable, console CLI, PyAV,
  recursive ONNX Runtime package lookup, no model weights, bundle size,
  portable zip, installer, isolated offscreen start (alive after 8 s), clean
  stderr, run log existence and no `app.unhandled` log entry.
- `dist\Vigil-3.3.0-source.zip` (plus `.sha256`) generated from the annotated
  `v3.3.0` git tag; `dist\vigil.sbom.cdx.json` regenerated (CycloneDX 1.5).
- Full test suite: **769 passed, 8 skipped**; license check **21 components /
  7 model notices**; browser E2E and visual review passed. Full face-capable
  `pip-audit --strict` reports Pillow 13.0.0 `CVE-2026-137940` (no fixed
  release; optional InsightFace/scikit-image chain) and no other advisories.

Clean-VM install/click-through/service boot and code signing remain manual
verification steps; the installer is unsigned. Local Docker was unavailable on
this host (daemon named-pipe `Internal Server Error`), and direct go2rtc
download hit the host trust-store SSL error; these remain external gates.

## v3.2.0 local build result (25 December 2026)

Built with clean Python 3.12.10, PyInstaller 6.22.3, PySide6 6.12.1,
onnxruntime 1.32.0 (CPU; model weights still user-fetched), OpenCV
4.11.0.86 and cryptography 51.0.1. No dlib/CUDA DLLs were present in this
build environment, so the bundle stays in CPU/motion/ONNX mode until the
user installs matching optional runtimes/models.

- `dist\Vigil` one-directory bundle: 348.9 MB, 15.61 MB `Vigil.exe`.
- `dist\Vigil-portable-3.2.0.zip`: 133.6 MB,
  SHA256 `3F0DA4546C2090770E8B6386092F499059674E329A83589BA3019886D85DA231`.
- `dist\installer\Vigil-3.2.0-setup.exe` (Inno Setup 6.7.3): 88.7 MB,
  SHA256 `E72644A3E6EA9060A69EB62AB335D0097E7B69881DD2931FEBF95D561C6D1DC8`.
- `scripts\release_check.ps1` passed bundle executable, bundle size, portable
  zip, installer, isolated offscreen start (alive after 8 s), clean stderr, run
  log existence and no `app.unhandled` log entry.
- Headless end-to-end smoke on the same build passed: `vigil setup` →
  `config set` (record enabled/continuous/1 s) → `vigil serve` →
  login/pages → add a local video camera via API → recording segment indexed
  → `/api/clips/export` returned a valid MP4 → backup create/list →
  diagnostics/metrics/audit/licenses.

Clean-VM install/click-through and code signing remain manual verification
steps; the installer is unsigned.

## v3.1.0 local build result (25 December 2026)

Built with clean Python 3.12.10, PyInstaller 6.22.3, PySide6 6.12.1,
onnxruntime 1.32.0 (CPU; model weights still user-fetched), OpenCV
4.11.0.86 and cryptography 51.0.1. No dlib/CUDA DLLs were present in this
clean build environment, so the bundle stays in CPU/motion/ONNX mode until
the user installs matching optional runtimes/models.

- `dist\Vigil` one-directory bundle: 348.9 MB, 16.35 MB `Vigil.exe`.
- `dist\Vigil-portable-3.1.0.zip`: 133.6 MB,
  SHA256 `C9DC2017BA2D4527D4B0EFD19D2E54318A779382F4C87245EA470F9671A93E97`.
- `dist\installer\Vigil-3.1.0-setup.exe` (Inno Setup 6.7.3): 88.6 MB,
  SHA256 `41E3B52731CA3D7ECBFD1ECD5773AB97032FC217C3EBCE97C2264DCE387675FF`.
- `scripts\release_check.ps1` passed bundle executable, bundle size, portable
  zip, installer, isolated offscreen start (alive after 8 s), clean stderr,
  run log existence and no `app.unhandled` log entry.

Clean-VM install/click-through and code signing remain manual verification
steps; the installer is unsigned.

## Historical result (2.3-era local build, 16 November 2026)

Kept for comparison only; the bundle now defaults to no dlib/CUDA DLLs.

- PyInstaller 6.22.3, PyInstaller hooks 2026.10.
- CPython 3.9.23 from a conda environment with a dlib build for CUDA.
- PySide6-Essentials 6.9.3, OpenCV 4.12.0, dlib 20.0.0 with CUDA.
- Bundle size: about 1200 MB. dlib, OpenCV, Qt, and the CUDA math libraries
  account for most of it. The portable zip is 635.7 MB and the installer is
  386.6 MB.
- `dist\Vigil\_internal` contains the checkmark PNGs, the dlib package
  directory, `cudart64_110.dll`, `cudnn64_9.dll`, `cublas64_11.dll`, and
  `cublasLt64_11.dll`. The two cublas files alone are about 603 MB, because
  this machine has a CUDA 11 runtime and PyInstaller followed dlib's DLL
  dependencies. There is no `cublasLt64_12.dll`, because CUDA 12 is not
  installed. `build_cuda.ps1` reports that as a warning.
- The bundle also contains `icuuc75.dll` (2.5 MB) and `icudt75.dll`
  (29.3 MB). They came from another conda environment on `PATH`, not from the
  build prefix, so the spec's ICU filter did not drop them. The build starts
  and selects the CNN backend on CUDA with them present. No unversioned conda
  `icuuc.dll`, the file behind the earlier `0xc0000139` failure, is present.

The build was smoke tested by starting `Vigil.exe` with
`QT_QPA_PLATFORM=offscreen`, waiting eight seconds, and checking that the
process was still alive. It was. The developer log contained only the
expected warnings for the missing landmark and ResNet models, which means
the window, the Qt plugin load, and the backend probe all worked. No fatal
exception appeared.

That smoke test does not replace a click-through on a real display. Run the
executable on the target machine before distributing it. The portable zip was
also extracted into an empty folder and started with `PATH` reduced to
`%SystemRoot%\System32;%SystemRoot%` and no `PYTHONHOME` or `PYTHONPATH`; it
stayed alive and selected the CNN backend on the GPU.

## Why PySide6 6.9.3 locally

Qt 6.10 links ICU with unversioned symbols on Windows. In this conda
environment, OpenCV loads conda ICU 75 in the same process, and the two
cannot coexist. The first stylesheet call dies with `0xc0000139`. PySide6
6.9.3 has no ICU dependency on Windows and works.

`pyproject.toml` allows `PySide6-Essentials>=6.7,<6.13`. The recorded v3.1.0
release build used PySide6 6.12.1 on CPython 3.12 in a clean environment. If
you build in a conda prefix with mixed Qt/ICU files, test the stylesheet path
before shipping and keep the unversioned ICU filter in the spec.

## Distributing

Copy the whole `dist\Vigil` folder. Do not copy only the executable. On first
run the application creates its data directory under `%LOCALAPPDATA%\Vigil`.
Fetch the model files on the target machine or copy an existing `models`
folder and point `face.models_dir` at it.

The bundle is unsigned. Windows SmartScreen may warn on first launch. Sign
the executable if that matters for your deployment.

## Reproducing the build

```powershell
.\scripts\setup_env.ps1 -SkipModels
.\scripts\build_cpu.ps1 -Clean
dist\Vigil\Vigil.exe
```

The `-Clean` switch clears the PyInstaller work directory first. Use it when
you change the spec, the dependencies, or the Python version. Incremental
builds are faster but can keep stale binaries.
