"""Runtime report used by the Diagnostics page and the gray-box probe.

The report is plain data. Nothing here touches a queue or starts a worker, so
it is safe to call from the GUI thread while the pipeline runs.
"""

from __future__ import annotations

import os
import shutil
import sys
import time
from pathlib import Path
from typing import Any, Dict

from .analysis.backend import (
    CNN_MODEL,
    FACE_MODEL,
    LEGACY_SHAPE_MODEL,
    SHAPE_MODEL,
    resolve_shape_model,
)
from .licenses import model_notices
from .paths import (
    backups_dir,
    cache_dir,
    db_path,
    models_for,
    people_dir,
    recordings_dir,
    snapshots_dir,
)


def _model_state(directory: Path, config=None) -> Dict[str, bool]:
    state = {
        CNN_MODEL: (directory / CNN_MODEL).is_file(),
        SHAPE_MODEL: (directory / SHAPE_MODEL).is_file(),
        FACE_MODEL: (directory / FACE_MODEL).is_file(),
    }
    if not state[SHAPE_MODEL] and resolve_shape_model(directory) is not None:
        state[LEGACY_SHAPE_MODEL] = True
    if config is not None and getattr(config.detection, "enabled", False):
        try:
            from .model_manager import resolve_object_model_path

            object_path = resolve_object_model_path(config, directory)
            state["objects/%s" % config.detection.model] = bool(
                object_path is not None and object_path.is_file()
            )
        except Exception:
            pass
    if config is not None and getattr(config.face, "detector", None) == "insightface":
        try:
            from .analysis.insightface_backend import PACKS, resolve_model_dir

            spec = PACKS.get(config.face.insightface_model)
            if spec is not None:
                pack_dir = resolve_model_dir(directory, spec.name)
                minimums = {
                    spec.detector: spec.detector_min_bytes,
                    spec.recognizer: spec.recognizer_min_bytes,
                }
                for name in (spec.detector, spec.recognizer):
                    key = "insightface/%s/%s" % (spec.name, name)
                    path = pack_dir / name if pack_dir else None
                    state[key] = bool(
                        path
                        and path.is_file()
                        and path.stat().st_size >= minimums[name]
                    )
        except Exception:
            pass
    return state


def _count(reader, method: str):
    action = getattr(reader, method, None)
    if not callable(action):
        return None
    try:
        return int(action())
    except Exception:
        return None


def _ffmpeg_hwaccels():
    try:
        from .video.decode import ffmpeg_hwaccels

        return ffmpeg_hwaccels()
    except Exception:
        return []


def _liveness_report(context) -> Dict[str, Any]:
    status = getattr(getattr(context, "liveness_checker", None), "status", None)
    report = dict(status) if isinstance(status, dict) else {
        "enabled": False,
        "available": False,
        "reason": "not configured",
    }
    report.setdefault("validated", False)
    report.setdefault(
        "caveat",
        "No anti-spoofing/liveness model has been validated; optical spoofing is possible.",
    )
    return report


def _object_report(context) -> Dict[str, Any]:
    detector = getattr(context, "object_detector", None)
    status = getattr(detector, "status", None)
    return {
        "available": bool(getattr(status, "available", False)),
        "reason": getattr(status, "reason", "not configured"),
        "provider": getattr(status, "provider", ""),
        "model": getattr(status, "model", ""),
        "labels": list(getattr(status, "labels", ()) or ()),
    }


def build_report(context) -> Dict[str, Any]:
    config = getattr(context, "config", None)
    data_path = Path(getattr(context, "data_path", "."))
    models = models_for(config, data_path) if config is not None else data_path / "models"
    status = getattr(context, "status", None)
    reader = getattr(context, "reader", None)

    report: Dict[str, Any] = {
        "generated_at": time.time(),
        "pid": os.getpid(),
        "python": sys.version.split()[0],
        "platform": sys.platform,
        "paths": {
            "data": str(data_path),
            "database": str(db_path(config, data_path)) if config is not None else "",
            "models": str(models),
            "people": str(people_dir(config, data_path)) if config is not None else "",
            "snapshots": str(snapshots_dir(config, data_path))
            if config is not None
            else "",
            "recordings": str(recordings_dir(config, data_path))
            if config is not None
            else "",
            "cache": str(cache_dir(config, data_path)) if config is not None else "",
            "backups": str(backups_dir(config, data_path)) if config is not None else "",
        },
        "models": _model_state(models, config),
        "backend": {
            "available": getattr(status, "available", None),
            "cuda": getattr(status, "cuda", None),
            "cudnn": getattr(status, "cudnn", None),
            "detector": getattr(status, "detector", None),
            "provider": getattr(status, "provider", None),
            "model": getattr(status, "model", None),
            "model_id": getattr(context, "model_id", None),
            "recognition": getattr(status, "recognition", None),
            "shape_model": getattr(status, "shape_model", ""),
            "reason": getattr(status, "reason", None),
            "can_embed": bool(getattr(getattr(context, "backend", None), "can_embed", False)),
        },
        "objects": _object_report(context),
        "liveness": _liveness_report(context),
        "database": {
            "events": _count(reader, "count_events"),
            "notifications": _count(reader, "count_notifications"),
            "people": _count(reader, "count_people"),
            "snapshots": _count(reader, "count_snapshots"),
            "unknown_clusters": _count(reader, "count_unknown_clusters"),
        },
        "config": {},
        "runtime": {},
        "providers": {},
        "disk": {},
        "ports": {},
        "licenses": {
            "bundle": "THIRD_PARTY_LICENSES.md",
            "models": model_notices(),
        },
        "media": {},
        "recording": {},
        "storage": {},
        "restream": (
            context.restream.status(include_paths=True)
            if getattr(context, "restream", None) is not None
            else {}
        ),
        "backup": (
            context.backup_scheduler.status()
            if getattr(context, "backup_scheduler", None) is not None
            else {}
        ),
        "web": {},
        "config_warnings": [],
    }

    recordings = getattr(context, "recordings", None)
    storage = getattr(context, "storage_manager", None)
    if recordings is not None and hasattr(recordings, "status"):
        try:
            report["recording"] = recordings.status()
        except Exception as err:
            report["recording"] = {"error": str(err)}
    if storage is not None and hasattr(storage, "stats"):
        try:
            report["storage"] = storage.stats()
        except Exception as err:
            report["storage"] = {"error": str(err)}
    web = getattr(context, "web", None)
    if web is not None:
        report["web"] = {
            "running": True,
            "url": getattr(web, "url", ""),
            "error": getattr(web, "error", None),
        }
    else:
        report["web"] = {
            "running": False,
            "url": "",
            "error": getattr(context, "web_error", None),
        }

    if config is not None:
        try:
            from .video.recording import media_report

            report["media"] = media_report(config)
        except Exception as err:
            report["media"] = {
                "ffmpeg_path": None,
                "ffmpeg_source": "none",
                "ffmpeg_version": "",
                "pyav_available": False,
                "record_backends": {},
                "error": str(err),
            }
        report["config"] = {
            "cameras": [camera.id for camera in config.cameras],
            "enabled_cameras": [camera.id for camera in config.cameras if camera.enabled],
            "analysis_fps": config.inference.analysis_fps,
            "queue_size": config.inference.queue_size,
            "detector": config.face.detector,
            "motion_enabled": config.motion.enabled,
            "record_segment_s": config.record.segment_s,
            "event_retention_days": config.storage.event_retention_days,
            "schema": config.schema,
            "record_enabled": config.record.enabled,
            "api_enabled": config.api.enabled,
            "detection_enabled": config.detection.enabled,
            "liveness_enabled": config.liveness.enabled,
            "face_encryption": config.privacy.encrypt_embeddings,
        }
        report["providers"] = {
            "face": {
                "detector": getattr(status, "detector", None),
                "provider": getattr(status, "provider", None),
                "model": getattr(status, "model", None),
                "cuda": getattr(status, "cuda", None),
            },
            "objects": report.get("objects") or {},
            "liveness": _liveness_report(context),
            "video_decode": {
                "configured": config.hardware.decode,
                "recording_backend": report["recording"].get("mode")
                if isinstance(report.get("recording"), dict)
                else None,
                "ffmpeg_hwaccels": _ffmpeg_hwaccels(),
            },
        }
        data_root = data_path if data_path.exists() else data_path.parent
        try:
            usage = shutil.disk_usage(str(data_root))
            report["disk"] = {
                "path": str(data_root),
                "total_gb": round(usage.total / 1e9, 2),
                "free_gb": round(usage.free / 1e9, 2),
                "used_pct": round(100.0 * usage.used / usage.total, 1)
                if usage.total
                else 0.0,
            }
        except OSError as err:
            report["disk"] = {"error": str(err)}
        listen = str(config.api.listen or "")
        host, _, port = listen.rpartition(":")
        report["ports"] = {
            "api_listen": listen,
            "host": host.strip("[]"),
            "port": int(port) if port.isdigit() else None,
            "tls": bool(config.api.tls_cert),
            "loopback_only": host.strip("[]") in ("127.0.0.1", "::1", "localhost"),
        }
        warnings = []
        host_text = host.strip("[]")
        if config.api.enabled and not config.api.tls_cert and host_text not in (
            "127.0.0.1",
            "::1",
            "localhost",
        ):
            warnings.append(
                "api.listen is not loopback and TLS is not configured; use a TLS reverse proxy"
            )
        if config.record.enabled:
            mode = (
                report["recording"].get("mode")
                if isinstance(report.get("recording"), dict)
                else ""
            )
            if mode == "opencv_reencode":
                warnings.append(
                    "recording is using OpenCV re-encode fallback (no FFmpeg/PyAV); install a stream-copy backend"
                )
            if mode == "unavailable":
                warnings.append("recording is enabled but no recording backend is available")
            for camera_id, backend in (report.get("media") or {}).get(
                "record_backends", {}
            ).items():
                if backend.get("mode") == "opencv_reencode":
                    warnings.append(
                        "camera %s uses OpenCV re-encode fallback (mp4v) because no "
                        "FFmpeg/PyAV stream-copy backend is available; browser playback may fail"
                        % camera_id
                    )
            if config.record.min_free_gb <= 0:
                warnings.append("record.min_free_gb is 0; disk-full emergency deletion is disabled")
        if config.detection.enabled and not report["objects"].get("available"):
            warnings.append(
                "object detection is enabled but unavailable: %s"
                % report["objects"].get("reason", "missing model")
            )
        if config.liveness.enabled and not report["providers"]["liveness"].get("available"):
            warnings.append(
                "liveness is enabled but unavailable: %s"
                % report["providers"]["liveness"].get("reason", "missing model")
            )
        if config.face.detector != "none":
            warnings.append(
                "face recognition is enabled; confirm explicit opt-in, signage, lawful basis and retention"
            )
        report["config_warnings"] = warnings

    stats = getattr(context, "stats", None)
    if callable(stats):
        try:
            report["runtime"] = stats()
        except Exception as err:
            report["runtime"] = {"error": str(err)}
    return report


def _fmt(value) -> str:
    if value is None:
        return "unknown"
    if isinstance(value, bool):
        return "yes" if value else "no"
    return str(value)


def format_report(report: Dict[str, Any]) -> str:
    stamp = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(report["generated_at"]))
    lines = [
        "Vigil diagnostics  %s" % stamp,
        "process %s, Python %s, %s"
        % (report.get("pid"), report.get("python"), report.get("platform")),
        "",
        "Paths",
    ]
    for name, value in (report.get("paths") or {}).items():
        lines.append("  %-10s %s" % (name, value))

    models = report.get("models") or {}
    lines.append("")
    lines.append("Models")
    for name, present in models.items():
        lines.append("  %-38s %s" % (name, "present" if present else "MISSING"))

    backend = report.get("backend") or {}
    lines.append("")
    lines.append("Backend")
    lines.append("  detector   %s" % _fmt(backend.get("detector")))
    lines.append("  provider   %s" % _fmt(backend.get("provider")))
    lines.append("  model      %s" % _fmt(backend.get("model")))
    if backend.get("model_id"):
        lines.append("  model id   %s" % _fmt(backend.get("model_id")))
    lines.append("  CUDA       %s" % _fmt(backend.get("cuda")))
    lines.append("  cuDNN      %s" % _fmt(backend.get("cudnn")))
    lines.append("  embedding  %s" % _fmt(backend.get("can_embed")))
    lines.append("  reason     %s" % _fmt(backend.get("reason")))

    media = report.get("media") or {}
    if media:
        lines.append("")
        lines.append("Media")
        lines.append(
            "  ffmpeg     %s (%s)"
            % (_fmt(media.get("ffmpeg_path") or "not found"), _fmt(media.get("ffmpeg_source")))
        )
        if media.get("ffmpeg_version"):
            lines.append("  version    %s" % _fmt(media.get("ffmpeg_version")))
        lines.append("  PyAV       %s" % _fmt(media.get("pyav_available")))
        for camera_id, backend in (media.get("record_backends") or {}).items():
            lines.append(
                "  record %-10s %s (%s)"
                % (
                    camera_id,
                    _fmt(backend.get("mode")),
                    "available" if backend.get("available") else "unavailable",
                )
            )
            if backend.get("reason"):
                lines.append("    %s" % backend.get("reason"))

    objects = report.get("objects") or {}
    lines.append("")
    lines.append("Objects")
    lines.append("  available  %s" % _fmt(objects.get("available")))
    lines.append("  provider   %s" % _fmt(objects.get("provider")))
    lines.append("  model      %s" % _fmt(objects.get("model")))
    lines.append("  reason     %s" % _fmt(objects.get("reason")))

    database = report.get("database") or {}
    lines.append("")
    lines.append("Database")
    for name, value in database.items():
        lines.append("  %-16s %s" % (name, _fmt(value)))

    config = report.get("config") or {}
    if config:
        lines.append("")
        lines.append("Config")
        lines.append(
            "  cameras    %s" % (", ".join(config.get("cameras") or []) or "none")
        )
        lines.append(
            "  enabled    %s"
            % (", ".join(config.get("enabled_cameras") or []) or "none")
        )
        lines.append(
            "  fps %s, queue %s, detector %s, motion %s"
            % (
                _fmt(config.get("analysis_fps")),
                _fmt(config.get("queue_size")),
                _fmt(config.get("detector")),
                _fmt(config.get("motion_enabled")),
            )
        )

    web = report.get("web") or {}
    if web:
        lines.append("")
        lines.append("Web/API")
        lines.append("  running    %s" % _fmt(web.get("running")))
        lines.append("  url        %s" % _fmt(web.get("url") or "not running"))
        if web.get("error"):
            lines.append("  error      %s" % _fmt(web.get("error")))
    disk = report.get("disk") or {}
    if disk and not disk.get("error"):
        lines.append("")
        lines.append("Disk")
        lines.append(
            "  %s: %.1f GB free of %.1f GB (%.0f%% used)"
            % (
                disk.get("path"),
                float(disk.get("free_gb") or 0),
                float(disk.get("total_gb") or 0),
                float(disk.get("used_pct") or 0),
            )
        )
    recording = report.get("recording") or {}
    if recording:
        lines.append("")
        lines.append("Recording")
        lines.append(
            "  backend %s, segments %s, bytes %s"
            % (
                _fmt(recording.get("mode")),
                _fmt(recording.get("segments")),
                _fmt(recording.get("bytes")),
            )
        )
    warnings = report.get("config_warnings") or []
    if warnings:
        lines.append("")
        lines.append("Config warnings")
        for warning in warnings:
            lines.append("  - %s" % warning)

    runtime = report.get("runtime") or {}
    if runtime:
        lines.append("")
        lines.append("Runtime")
        threads = runtime.get("threads") or []
        alive = sum(1 for thread in threads if thread.get("alive"))
        lines.append("  threads    %d alive, %d dead" % (alive, len(threads) - alive))
        for thread in threads:
            if not thread.get("alive"):
                lines.append("    DEAD %s" % thread.get("name"))
        for key in ("inference", "database", "notifier"):
            block = runtime.get(key)
            if isinstance(block, dict):
                lines.append(
                    "  %-10s %s"
                    % (key, ", ".join("%s=%s" % (k, v) for k, v in block.items()))
                )
        for camera in runtime.get("cameras") or []:
            decode = camera.get("decode") or {}
            lines.append(
                "  camera %-10s state=%s frames=%s reconnects=%s inference_sent=%s decode=%s"
                % (
                    camera.get("camera_id"),
                    camera.get("state"),
                    camera.get("frames"),
                    camera.get("reconnects"),
                    camera.get("inference_sent"),
                    decode.get("actual", "unknown"),
                )
            )
    return "\n".join(lines)
