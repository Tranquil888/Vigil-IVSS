"""Read-only calibration/status report for the People page and CLI."""

from __future__ import annotations

import time
from typing import Any, Dict, List

from .analysis.thresholds import effective_face_config


def build_calibration_report(context) -> Dict[str, Any]:
    config = getattr(context, "config", None)
    reader = getattr(context, "reader", None)
    model_id = str(getattr(context, "model_id", "") or "")
    face = (
        effective_face_config(config.face, model_id)
        if config is not None
        else None
    )
    people_rows: List[Dict[str, Any]] = []
    total_images = 0
    total_embeddings = 0
    warnings: List[str] = []
    if reader is not None:
        for row in reader.people():
            pid = int(row["id"])
            images = reader.person_images(pid)
            embeddings = reader.embeddings(pid, model_id or None)
            total_images += len(images)
            total_embeddings += len(embeddings)
            threshold = row.get("threshold_override")
            if threshold is None and face is not None:
                threshold = (
                    face.insightface_known_threshold
                    if model_id.startswith("insightface")
                    else face.known_threshold
                )
            if len(embeddings) == 0 and bool(row.get("enabled", 1)):
                warnings.append(
                    "enabled person %s has no embeddings for %s"
                    % (row.get("name") or pid, model_id or "active model")
                )
            people_rows.append(
                {
                    "id": pid,
                    "name": row.get("name") or "",
                    "role": row.get("role") or "resident",
                    "enabled": bool(row.get("enabled", 1)),
                    "threshold_override": row.get("threshold_override"),
                    "effective_known_threshold": threshold,
                    "photos": len(images),
                    "embeddings": len(embeddings),
                    "has_avatar": bool(row.get("avatar_path")),
                }
            )
    return {
        "generated_at": time.time(),
        "model_id": model_id,
        "thresholds": (
            {
                "known": face.known_threshold,
                "unknown": face.unknown_threshold,
                "margin": face.margin,
                "min_votes": face.min_votes,
                "gallery_score": face.gallery_score,
                "insightface_known": face.insightface_known_threshold,
                "insightface_unknown": face.insightface_unknown_threshold,
            }
            if face is not None
            else {}
        ),
        "totals": {
            "people": len(people_rows),
            "enabled_people": sum(1 for item in people_rows if item["enabled"]),
            "photos": total_images,
            "embeddings": total_embeddings,
        },
        "people": people_rows,
        "warnings": warnings,
        "notes": [
            "Threshold defaults are calibrated guidance; recalibrate on your own gallery.",
            "Use scripts/eval_recognition.py for leave-one-out evaluation and scripts/recognition_validation.py for held-out checks.",
            "No embeddings or raw biometric vectors are included in this report.",
        ],
    }
