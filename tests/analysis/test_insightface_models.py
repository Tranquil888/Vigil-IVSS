"""Optional checks that need InsightFace, ONNX Runtime, and a model pack."""

import os
from pathlib import Path

import cv2
import numpy as np
import pytest

from vigil.analysis import insightface_backend as ifb

MODELS = Path(os.environ.get("VIGIL_MODELS_DIR", "models")).resolve()
PACK = os.environ.get("VIGIL_INSIGHTFACE_TEST_MODEL", "buffalo_s")
PACK_SPEC = ifb.PACKS[PACK]
PACK_DIR = ifb.resolve_model_dir(MODELS, PACK)


def _has_models():
    if PACK_DIR is None:
        return False
    try:
        import insightface  # noqa: F401
        import onnxruntime  # noqa: F401
    except Exception:
        return False
    return True


HAS_MODELS = _has_models()
DATASET = Path("data/chokepoint/faces")
HAS_DATA = DATASET.is_dir() and any(DATASET.rglob("*.jpg"))

pytestmark = [
    pytest.mark.insightface,
    pytest.mark.skipif(
        not HAS_MODELS,
        reason="InsightFace or the %s model pack is not installed" % PACK,
    ),
    pytest.mark.skipif(
        not HAS_DATA,
        reason="ChokePoint face crops are not available under data/chokepoint/faces",
    ),
]


def _image(person, index):
    files = sorted((DATASET / person).glob("*.jpg"))
    assert len(files) > index, "%s has too few images" % person
    image = cv2.imread(str(files[index]))
    assert image is not None
    return image


def _distance(first, second):
    return float(np.linalg.norm(first - second))


def test_real_backend_detects_tiny_crops_and_embeds_them(tmp_path):
    backend = ifb.InsightFaceBackend(MODELS, model=PACK, device="auto")
    try:
        assert backend.status.available is True
        assert backend.status.detector == "insightface"
        assert backend.can_embed is True
        image = _image("P1-0001", 0)
        assert image.shape[0] == 96
        rects = backend.detect(image)
        assert rects, "a 96x96 ChokePoint crop should be detected adaptively"
        vector = backend.embed(image, rects[0])
        assert vector is not None
        assert vector.shape == (512,)
        assert np.isclose(np.linalg.norm(vector), 1.0, atol=1e-4)
        again = backend.embed(image, rects[0])
        assert again is not None
        assert np.allclose(vector, again, atol=1e-6)
    finally:
        backend.close()


def test_real_backend_separates_people_with_calibrated_margin():
    backend = ifb.InsightFaceBackend(MODELS, model=PACK, device="auto")
    try:
        same_a = _image("P1-0001", 0)
        same_b = _image("P1-0001", 1)
        other = _image("P1-0003", 0)
        vectors = []
        for image in (same_a, same_b, other):
            rects = backend.detect(image)
            assert rects
            vector = backend.embed(image, rects[0])
            assert vector is not None
            vectors.append(vector)
        genuine_distance = _distance(vectors[0], vectors[1])
        impostor_distance = _distance(vectors[0], vectors[2])
        assert genuine_distance < 0.95
        assert impostor_distance > 1.0
        assert genuine_distance < impostor_distance
    finally:
        backend.close()


def test_real_backend_cpu_fallback_is_reported_honestly():
    backend = ifb.InsightFaceBackend(MODELS, model=PACK, device="cpu")
    try:
        assert backend.status.available is True
        assert backend.status.cuda is False
        assert backend.status.provider == "CPUExecutionProvider"
        assert "CPU" in backend.status.reason
    finally:
        backend.close()
