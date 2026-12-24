"""Runtime report used by the Diagnostics page and the gray-box probe.

The report is plain data. Nothing here touches a queue or starts a worker, so
it is safe to call from the GUI thread while the pipeline runs.
"""

from __future__ import annotations

import os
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
from .paths import db_path, models_for, people_dir, snapshots_dir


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
        "liveness": (
            getattr(getattr(context, "liveness_checker", None), "status", None)
            or {"enabled": False, "available": False, "reason": "not configured"}
        ),
        "database": {
            "events": _count(reader, "count_events"),
            "notifications": _count(reader, "count_notifications"),
            "people": _count(reader, "count_people"),
            "snapshots": _count(reader, "count_snapshots"),
            "unknown_clusters": _count(reader, "count_unknown_clusters"),
        },
        "config": {},
        "runtime": {},
    }

    if config is not None:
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
        }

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
            lines.append(
                "  camera %-10s state=%s frames=%s reconnects=%s inference_sent=%s"
                % (
                    camera.get("camera_id"),
                    camera.get("state"),
                    camera.get("frames"),
                    camera.get("reconnects"),
                    camera.get("inference_sent"),
                )
            )
    return "\n".join(lines)
