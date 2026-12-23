from vigil.analysis.thresholds import effective_face_config
from vigil.config.models import FaceConfig


def test_dlib_thresholds_are_unchanged():
    face = FaceConfig(detector="dlib_cnn")
    effective = effective_face_config(face, "dlib_resnet_v1")
    assert effective.known_threshold == 0.28
    assert effective.unknown_threshold == 0.38
    assert effective.margin == 0.05
    assert effective.unknown_merge_threshold == 0.6


def test_insightface_uses_its_own_calibrated_thresholds():
    face = FaceConfig(
        detector="insightface",
        known_threshold=0.28,
        unknown_threshold=0.38,
        margin=0.05,
        unknown_merge_threshold=0.6,
    )
    effective = effective_face_config(face, "insightface_buffalo_s")
    assert effective.known_threshold == 0.95
    assert effective.unknown_threshold == 1.10
    assert effective.margin == 0.08
    assert effective.unknown_merge_threshold == 0.90
    assert effective.detector == "insightface"


def test_fake_or_unknown_model_ids_keep_dlib_thresholds():
    face = FaceConfig(detector="dlib_cnn", known_threshold=0.3, unknown_threshold=0.4)
    for model_id in ("", "fake", None):
        effective = effective_face_config(face, model_id)
        assert effective.known_threshold == 0.3
        assert effective.unknown_threshold == 0.4
