from __future__ import annotations

from ..config.models import FaceConfig


def effective_face_config(face: FaceConfig, model_id: str | None) -> FaceConfig:
    """Return the decision thresholds that belong to the active embedding model.

    Embedding distances are model-specific: dlib's 128-d ResNet and
    InsightFace's 512-d ArcFace live on different scales. The configured
    InsightFace thresholds are only substituted for InsightFace model ids, so
    dlib and test backends keep the documented defaults.
    """
    if model_id and str(model_id).startswith("insightface_"):
        return face.model_copy(
            update={
                "known_threshold": face.insightface_known_threshold,
                "unknown_threshold": face.insightface_unknown_threshold,
                "margin": face.insightface_margin,
                "unknown_merge_threshold": (
                    face.insightface_unknown_merge_threshold
                ),
            }
        )
    return face
