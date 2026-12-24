"""Video decode acceleration selection and honest reporting."""

from __future__ import annotations

import shutil
import subprocess
from typing import Dict, Optional

import cv2

DECODE_MODES = ("auto", "none", "nvdec", "qsv", "vaapi", "d3d11va", "videotoolbox")

_CV2_ENUM_NAMES = {
    "auto": "VIDEO_ACCELERATION_ANY",
    "none": "VIDEO_ACCELERATION_NONE",
    "qsv": "VIDEO_ACCELERATION_MFX",
    "vaapi": "VIDEO_ACCELERATION_VAAPI",
    "d3d11va": "VIDEO_ACCELERATION_D3D11",
    "nvdec": "VIDEO_ACCELERATION_CUDA",
    "videotoolbox": "VIDEO_ACCELERATION_VIDEOTOOLBOX",
}

_LABELS = {
    "VIDEO_ACCELERATION_NONE": "software",
    "VIDEO_ACCELERATION_ANY": "auto",
    "VIDEO_ACCELERATION_VAAPI": "vaapi",
    "VIDEO_ACCELERATION_D3D11": "d3d11va",
    "VIDEO_ACCELERATION_MFX": "qsv",
    "VIDEO_ACCELERATION_CUDA": "nvdec",
    "VIDEO_ACCELERATION_VIDEOTOOLBOX": "videotoolbox",
}


def acceleration_value(mode: str) -> Optional[int]:
    name = _CV2_ENUM_NAMES.get(str(mode or "auto").lower())
    if not name:
        return None
    return getattr(cv2, name, None)


def acceleration_label(value) -> str:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return "unknown"
    for name, label in _LABELS.items():
        enum = getattr(cv2, name, None)
        if enum is not None and int(enum) == number:
            return label
    return "unknown"


def acceleration_open_params(mode: str = "auto") -> list:
    """Return VideoCapture open params for the requested decode mode."""
    requested = str(mode or "auto").lower()
    value = acceleration_value(requested)
    prop = getattr(cv2, "CAP_PROP_HW_ACCELERATION", None)
    if value is None or prop is None:
        return []
    return [int(prop), int(value)]


def hardware_acceleration_status(capture, mode: str = "auto") -> Dict[str, str]:
    """Report the decode mode OpenCV claims after opening a capture."""
    requested = str(mode or "auto").lower()
    result = {
        "requested": requested,
        "actual": "software",
        "reason": "",
    }
    if requested == "none":
        result["reason"] = "software decode selected"
        return result
    if acceleration_value(requested) is None:
        result["reason"] = (
            "%s is not exposed by this OpenCV build; using software decode"
            % requested
        )
        return result
    try:
        prop = getattr(cv2, "CAP_PROP_HW_ACCELERATION", None)
        if prop is None:
            result["reason"] = "OpenCV has no hardware acceleration property"
            return result
        actual = acceleration_label(capture.get(prop))
        result["actual"] = actual
        if actual in ("unknown", "software"):
            result["reason"] = (
                "requested %s; OpenCV backend reports %s decode"
                % (requested, actual)
            )
        elif requested != "auto" and actual != requested and not (
            requested == "nvdec" and actual == "auto"
        ):
            result["reason"] = (
                "requested %s; decoder reported %s" % (requested, actual)
            )
    except Exception as err:
        result["reason"] = "hardware decode probe failed; using software: %s" % err
    return result


def apply_hardware_acceleration(capture, mode: str = "auto") -> Dict[str, str]:
    """Request an OpenCV hardware acceleration mode and report actual state."""
    requested = str(mode or "auto").lower()
    value = acceleration_value(requested)
    if requested == "none":
        return hardware_acceleration_status(capture, requested)
    if value is None:
        return hardware_acceleration_status(capture, requested)
    try:
        prop = getattr(cv2, "CAP_PROP_HW_ACCELERATION", None)
        if prop is None:
            return hardware_acceleration_status(capture, requested)
        capture.set(prop, value)
    except Exception as err:
        return {
            "requested": requested,
            "actual": "software",
            "reason": "hardware decode setup failed; using software: %s" % err,
        }
    return hardware_acceleration_status(capture, requested)


def ffmpeg_hwaccels(ffmpeg_bin: Optional[str] = None) -> list:
    binary = ffmpeg_bin or shutil.which("ffmpeg")
    if not binary:
        return []
    try:
        completed = subprocess.run(
            [binary, "-hide_banner", "-hwaccels"],
            capture_output=True,
            text=True,
            timeout=5,
        )
    except Exception:
        return []
    if completed.returncode != 0:
        return []
    lines = [line.strip() for line in completed.stdout.splitlines()]
    return [line for line in lines if line and line.lower() != "hardware acceleration methods:"]
