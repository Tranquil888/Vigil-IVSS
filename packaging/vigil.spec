# -*- mode: python ; coding: utf-8 -*-
"""One-directory PyInstaller bundle for Vigil.

The bundle is a GUI application with no console window. Models are not
bundled: they are downloaded by scripts/fetch_models.py and live in the data
directory. Browse the frozen output under dist/Vigil.
"""

import hashlib
import os
import subprocess
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_all, collect_submodules

ROOT = Path(SPECPATH).resolve().parent
SRC = ROOT / "src"

datas = []
binaries = []
hiddenimports = []


def collect(package):
    package_datas, package_binaries, package_hidden = collect_all(package)
    datas.extend(package_datas)
    binaries.extend(package_binaries)
    hiddenimports.extend(package_hidden)


# PySide6 brings its own hook and a huge module set. Only the runtime support
# packages and the pure Python dependencies are collected explicitly.
for name in (
    "vigil",
    "cv2",
    "sqlalchemy",
    "pydantic",
    "tomlkit",
    "psutil",
    "cryptography",
):
    collect(name)

hiddenimports.extend(collect_submodules("sqlalchemy.dialects.sqlite"))

# PyAV supplies the fallback stream-copy recorder when the system FFmpeg is
# absent. Collect it only when the build interpreter has the record extra.
try:
    import av  # noqa: F401
except ImportError:
    pass
else:
    collect("av")

# The checkmark and emblem assets are loaded by theme.py at run time, not imported.
RESOURCES = SRC / "vigil" / "gui" / "resources"
if RESOURCES.is_dir():
    datas.append((str(RESOURCES), "vigil/gui/resources"))
APP_ICON = str(RESOURCES / "vigil.ico") if (RESOURCES / "vigil.ico").is_file() else None

# dlib is optional. A build without dlib still runs in motion-only mode.
try:
    import dlib  # noqa: F401
except ImportError:
    pass
else:
    collect("dlib")

# InsightFace and its ONNX Runtime are optional. Collect them only when the
# build interpreter has them installed; runtime still falls back to dlib/CPU or
# motion-only mode when absent.
for name in ("insightface", "onnxruntime"):
    try:
        __import__(name)
    except ImportError:
        pass
    else:
        collect(name)

# Windows service support is optional and only present when the build
# interpreter has the winservice extra installed.
for name in ("win32serviceutil", "win32service", "servicemanager", "win32event", "win32api"):
    try:
        __import__(name)
    except ImportError:
        pass
    else:
        collect(name)

# Never ship package self-test datasets (e.g. onnxruntime/datasets/*.onnx)
# as if they were Vigil model weights; Vigil's own weights are user-fetched.
def _is_package_test_data(entry):
    try:
        source = str(entry[0]).replace("\\", "/").lower()
    except Exception:
        return False
    return "/onnxruntime/datasets/" in source or "/onnx/backend/test/data/" in source


datas = [entry for entry in datas if not _is_package_test_data(entry)]
binaries = [entry for entry in binaries if not _is_package_test_data(entry)]

CUDA_DLLS = ("cudnn64_9.dll", "cudart64_12.dll", "cublasLt64_12.dll")


def cuda_dirs():
    dirs = []
    for variable in ("CUDA_PATH", "CUDA_HOME"):
        value = os.environ.get(variable)
        if value:
            dirs.append(Path(value) / "bin")
    prefix = Path(sys.prefix)
    dirs.append(prefix / "Library" / "bin")
    dirs.append(prefix / "bin")
    site = prefix / "Lib" / "site-packages"
    for pattern in ("nvidia/cudnn/bin", "nvidia/cuda_runtime/bin", "nvidia/cublas/bin"):
        dirs.extend(site.glob(pattern))
    return dirs


def nvidia_signed(candidate: Path) -> bool:
    """Only bundle CUDA DLLs with a valid NVIDIA Authenticode signature."""
    if candidate.is_symlink():
        return False
    env = dict(os.environ)
    env["VIGIL_CUDA_CANDIDATE"] = str(candidate)
    command = (
        "$p = $env:VIGIL_CUDA_CANDIDATE; "
        "$s = Get-AuthenticodeSignature -LiteralPath $p; "
        "if ($s.Status -eq 'Valid' -and $s.SignerCertificate.Subject -match 'NVIDIA') "
        "{ Write-Output $s.SignerCertificate.Subject } else { exit 1 }"
    )
    try:
        result = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", command],
            capture_output=True,
            text=True,
            timeout=60,
            env=env,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return result.returncode == 0 and "NVIDIA" in result.stdout.upper()


# NVIDIA CUDA/cuDNN DLL redistribution terms must be verified before bundling.
# By default the bundle detects a user-installed runtime on PATH instead of
# copying NVIDIA binaries. Set VIGIL_BUNDLE_CUDA=1 only after legal review.
selected_cuda = []
if os.environ.get("VIGIL_BUNDLE_CUDA") == "1":
    for dll_name in CUDA_DLLS:
        for directory in cuda_dirs():
            candidate = directory / dll_name
            if candidate.is_file():
                if not nvidia_signed(candidate):
                    raise RuntimeError(
                        "Refusing CUDA DLL without a valid NVIDIA signature: %s"
                        % candidate
                    )
                binaries.append((str(candidate), "."))
                selected_cuda.append((dll_name, candidate))
                break


def is_conda_icu(entry):
    """Drop ICU DLLs copied from the conda prefix.

    Conda's unversioned icuuc.dll can shadow the ICU a newer Qt links, and
    the matching icudt data file is tens of megabytes the app does not need
    when Qt 6.9 has no ICU dependency. ICU files shipped inside PySide6 stay
    under their own versioned names.
    """
    source = Path(entry[1])
    conda_bin = (Path(sys.prefix) / "Library" / "bin").resolve()
    try:
        in_conda = source.resolve().parent == conda_bin
    except OSError:
        in_conda = False
    return in_conda and source.name.lower().startswith("icu")


a = Analysis(
    [str(ROOT / "packaging" / "entry.py")],
    pathex=[str(SRC)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["tkinter", "legacy", "tests", "PIL"],
    noarchive=False,
)

a.binaries = [entry for entry in a.binaries if not is_conda_icu(entry)]

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="Vigil",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    icon=APP_ICON,
)

# Console companion for headless/server management: vigil-cli.exe serve,
# vigil-cli.exe models ..., vigil-cli.exe doctor --json, etc.
cli_a = Analysis(
    [str(ROOT / "packaging" / "cli_entry.py")],
    pathex=[str(SRC)],
    binaries=list(binaries),
    datas=list(datas),
    hiddenimports=list(hiddenimports),
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["tkinter", "legacy", "tests", "PIL", "PySide6", "shiboken6"],
    noarchive=False,
)
cli_a.binaries = [entry for entry in cli_a.binaries if not is_conda_icu(entry)]
cli_pyz = PYZ(cli_a.pure)
cli_exe = EXE(
    cli_pyz,
    cli_a.scripts,
    [],
    exclude_binaries=True,
    name="vigil-cli",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,
    icon=APP_ICON,
)

coll = COLLECT(
    exe,
    cli_exe,
    a.binaries,
    cli_a.binaries,
    a.datas,
    cli_a.datas,
    strip=False,
    upx=False,
    name="Vigil",
)

if selected_cuda:
    dist_root = Path(globals().get("DISTPATH", ROOT / "dist")) / "Vigil"
    if dist_root.is_dir():
        lines = []
        for dll_name, source in selected_cuda:
            digest = hashlib.sha256(source.read_bytes()).hexdigest()
            lines.append("%s  %s" % (digest, dll_name))
        (dist_root / "cuda-dlls.sha256").write_text(
            "\n".join(lines) + "\n", encoding="utf-8"
        )
