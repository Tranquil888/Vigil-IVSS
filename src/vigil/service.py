"""Optional Windows service integration using pywin32.

The module imports no pywin32 code at import time, so headless Linux and
Windows installs without the ``winservice`` extra keep working. Every entry
point reports a clear reason when the platform or package is missing.
"""

from __future__ import annotations

import importlib
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

SERVICE_NAME = "Vigil"
DISPLAY_NAME = "Vigil NVR"
DESCRIPTION = (
    "Vigil local-first camera NVR, recording and web/API service."
)


class ServiceError(RuntimeError):
    pass


def service_supported() -> Tuple[bool, str]:
    if sys.platform != "win32":
        return False, "Windows service support is only available on Windows"
    return True, ""


def _load_pywin32():
    supported, reason = service_supported()
    if not supported:
        raise ServiceError(reason)
    try:
        wsu = importlib.import_module("win32serviceutil")
        ws = importlib.import_module("win32service")
        sm = importlib.import_module("servicemanager")
    except Exception as err:
        raise ServiceError(
            "pywin32 is required for Windows service commands; "
            "install it with: pip install 'vigil[winservice]' (%s)" % err
        ) from err
    return wsu, ws, sm


def _service_command(
    config_path: Optional[Path], data_dir: Optional[Path]
) -> Tuple[str, str]:
    extra = ["service", "run"]
    if config_path is not None:
        extra.extend(["--config", str(config_path)])
    if data_dir is not None:
        extra.extend(["--data-dir", str(data_dir)])
    if getattr(sys, "frozen", False):
        executable = Path(sys.executable)
        # Prefer the console companion when present in the frozen bundle.
        cli = executable.with_name("vigil-cli.exe")
        exe = str(cli if cli.is_file() else executable)
        return exe, subprocess.list2cmdline(extra)
    return sys.executable, subprocess.list2cmdline(["-m", "vigil.cli", *extra])


def _validate_paths(
    config_path: Optional[Path], data_dir: Optional[Path]
) -> Tuple[Optional[Path], Optional[Path]]:
    cfg = Path(config_path).expanduser() if config_path is not None else None
    if cfg is not None and not cfg.is_file():
        raise ServiceError("config file was not found: %s" % cfg)
    data = Path(data_dir).expanduser() if data_dir is not None else None
    if data is not None:
        if data.exists() and not data.is_dir():
            raise ServiceError("data path is not a directory: %s" % data)
        data.mkdir(parents=True, exist_ok=True)
    return cfg, data


def install_service(
    *,
    config_path: Optional[Path] = None,
    data_dir: Optional[Path] = None,
    start: bool = True,
    auto_start: bool = True,
) -> Dict[str, Any]:
    wsu, ws, _sm = _load_pywin32()
    cfg, data = _validate_paths(config_path, data_dir)
    exe, exe_args = _service_command(cfg, data)
    start_type = int(
        getattr(ws, "SERVICE_AUTO_START" if auto_start else "SERVICE_DEMAND_START", 2)
    )
    try:
        wsu.InstallService(
            None,
            SERVICE_NAME,
            DISPLAY_NAME,
            startType=start_type,
            exeName=exe,
            exeArgs=exe_args,
            description=DESCRIPTION,
        )
        if start:
            try:
                wsu.StartService(SERVICE_NAME)
            except Exception:
                # The service may already be running; report installation.
                pass
    except ServiceError:
        raise
    except Exception as err:
        raise ServiceError("could not install the Windows service: %s" % err) from err
    return {
        "ok": True,
        "service": SERVICE_NAME,
        "executable": exe,
        "args": exe_args,
        "started": bool(start),
    }


def uninstall_service() -> Dict[str, Any]:
    wsu, _ws, _sm = _load_pywin32()
    try:
        try:
            wsu.StopService(SERVICE_NAME)
        except Exception:
            pass
        wsu.RemoveService(SERVICE_NAME)
    except Exception as err:
        raise ServiceError("could not remove the Windows service: %s" % err) from err
    return {"ok": True, "service": SERVICE_NAME, "removed": True}


def start_service() -> Dict[str, Any]:
    wsu, _ws, _sm = _load_pywin32()
    try:
        wsu.StartService(SERVICE_NAME)
    except Exception as err:
        raise ServiceError("could not start the Windows service: %s" % err) from err
    return {"ok": True, "service": SERVICE_NAME, "started": True}


def stop_service() -> Dict[str, Any]:
    wsu, _ws, _sm = _load_pywin32()
    try:
        wsu.StopService(SERVICE_NAME)
    except Exception as err:
        raise ServiceError("could not stop the Windows service: %s" % err) from err
    return {"ok": True, "service": SERVICE_NAME, "stopped": True}


def service_status() -> Dict[str, Any]:
    wsu, _ws, _sm = _load_pywin32()
    try:
        status = wsu.QueryServiceStatus(SERVICE_NAME)
        return {"ok": True, "service": SERVICE_NAME, "status": status}
    except Exception as err:
        raise ServiceError("could not query the Windows service: %s" % err) from err


def run_service(
    *, config_path: Optional[Path] = None, data_dir: Optional[Path] = None
) -> int:
    wsu, _ws, sm = _load_pywin32()
    cfg, data = _validate_paths(config_path, data_dir)
    exe, exe_args = _service_command(cfg, data)

    class VigilWindowsService(wsu.ServiceFramework):
        _svc_name_ = SERVICE_NAME
        _svc_display_name_ = DISPLAY_NAME
        _svc_description_ = DESCRIPTION

        def __init__(self, args):
            super().__init__(args)
            self._stop = threading.Event()

        def SvcStop(self):
            self.ReportServiceStatus(getattr(importlib.import_module("win32service"), "SERVICE_STOP_PENDING", 3))
            self._stop.set()

        def SvcDoRun(self):
            try:
                sm.LogInfoMsg("Vigil service starting")
            except Exception:
                pass
            process = None
            try:
                process = subprocess.Popen(
                    subprocess.list2cmdline([exe]) + " " + exe_args,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                while not self._stop.wait(0.5):
                    if process.poll() is not None:
                        break
            finally:
                if process is not None and process.poll() is None:
                    process.terminate()
                    try:
                        process.wait(timeout=5)
                    except Exception:
                        process.kill()

    try:
        sm.Initialize()
        sm.PrepareToHostSingle(VigilWindowsService)
        sm.StartServiceCtrlDispatcher()
    except Exception as err:
        raise ServiceError("Windows service dispatcher failed: %s" % err) from err
    return 0
