"""Import ONNX Runtime with optional provider runtime libraries discoverable.

The ``onnxruntime-openvino`` wheel ships the provider bridge but expects the
``openvino`` Python package's native libraries to be on the loader search
path. When the user has installed ``openvino``, add its ``libs`` directory
before importing ONNX Runtime so the provider can actually initialize instead
of silently falling back to CPU.
"""

from __future__ import annotations

import importlib.util
import os
import threading
from pathlib import Path
from typing import Any, List, Optional

_LOCK = threading.Lock()
_ORT: Any = None
_DLL_HANDLES: List[Any] = []
_DLL_DIRS_ADDED: List[str] = []


def _openvino_lib_dir() -> Optional[Path]:
    try:
        spec = importlib.util.find_spec("openvino")
    except Exception:
        return None
    if spec is None or not spec.submodule_search_locations:
        return None
    for location in list(spec.submodule_search_locations):
        candidate = Path(location) / "libs"
        if candidate.is_dir():
            return candidate
    return None


def prepare_provider_runtimes() -> None:
    """Best-effort native library search path setup for installed providers."""
    libs = _openvino_lib_dir()
    if libs is None:
        return
    libs_text = str(libs.resolve())
    if os.name == "nt":
        if libs_text not in _DLL_DIRS_ADDED:
            try:
                _DLL_HANDLES.append(os.add_dll_directory(libs_text))
                _DLL_DIRS_ADDED.append(libs_text)
            except (AttributeError, OSError):
                pass
        path = os.environ.get("PATH", "")
        entries = [item for item in path.split(os.pathsep) if item]
        if libs_text not in entries:
            os.environ["PATH"] = libs_text + (os.pathsep + path if path else "")
    else:
        path = os.environ.get("LD_LIBRARY_PATH", "")
        entries = [item for item in path.split(os.pathsep) if item]
        if libs_text not in entries:
            os.environ["LD_LIBRARY_PATH"] = libs_text + (
                os.pathsep + path if path else ""
            )
        if libs_text not in _DLL_DIRS_ADDED:
            _DLL_DIRS_ADDED.append(libs_text)
            try:
                import ctypes

                for name in ("libopenvino.so", "libopenvino.so.2500"):
                    candidate = libs / name
                    if candidate.is_file():
                        _DLL_HANDLES.append(
                            ctypes.CDLL(str(candidate), mode=ctypes.RTLD_GLOBAL)
                        )
                        break
            except Exception:
                pass


def import_onnxruntime() -> Any:
    """Return the shared onnxruntime module after provider path setup."""
    global _ORT
    if _ORT is not None:
        return _ORT
    with _LOCK:
        if _ORT is None:
            prepare_provider_runtimes()
            import onnxruntime

            try:
                onnxruntime.set_default_logger_severity(3)
            except Exception:
                pass
            _ORT = onnxruntime
    return _ORT
