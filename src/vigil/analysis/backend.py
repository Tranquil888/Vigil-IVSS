"""The only module that imports dlib. Everything above it works without it."""

from __future__ import annotations

import logging
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Tuple

import cv2
import numpy as np

from ..config.models import FaceConfig

Rect = Tuple[int, int, int, int]

CNN_MODEL = "mmod_human_face_detector.dat"
SHAPE_MODEL = "shape_predictor_5_face_landmarks.dat"
LEGACY_SHAPE_MODEL = "shape_predictor_68_face_landmarks.dat"
FACE_MODEL = "dlib_face_recognition_resnet_model_v1.dat"
MODEL_ID = "dlib_resnet_v1"

log = logging.getLogger(__name__)


def resolve_shape_model(models_dir: Path) -> Optional[Path]:
    """Prefer the CC0 5-point predictor; accept an existing 68-point file."""
    root = Path(models_dir)
    preferred = root / SHAPE_MODEL
    if preferred.is_file():
        return preferred
    legacy = root / LEGACY_SHAPE_MODEL
    if legacy.is_file():
        return legacy
    return None


@dataclass
class BackendStatus:
    available: bool
    cuda: bool
    detector: str
    reason: str
    cudnn: bool = False
    provider: str = ""
    model: str = ""
    recognition: bool = True
    shape_model: str = ""


def _cuda_available(dlib) -> bool:
    cuda = bool(getattr(dlib, "DLIB_USE_CUDA", False))
    try:
        return cuda and int(dlib.cuda.get_num_devices()) > 0
    except Exception:
        return False


def _cudnn_available() -> bool:
    """Best-effort probe. dlib has no API, so try the usual library names."""
    import ctypes

    for name in (
        "cudnn64_9.dll",
        "cudnn_ops64_9.dll",
        "cudnn64_8.dll",
        "cudnn_ops64_8.dll",
        "libcudnn.so.9",
        "libcudnn.so.8",
        "libcudnn.so",
    ):
        try:
            ctypes.CDLL(name)
            return True
        except OSError:
            continue
    return False


def probe_backend(
    face: FaceConfig, models_dir: Path, device: str = "auto"
) -> BackendStatus:
    if face.detector == "insightface":
        from .insightface_backend import probe_insightface

        return probe_insightface(face, models_dir, device=device)
    if face.detector == "none":
        return BackendStatus(
            False, False, "none", "face recognition is disabled in config"
        )
    try:
        import dlib
    except Exception as err:
        return BackendStatus(False, False, "none", "dlib is not installed: %s" % err)

    cuda = _cuda_available(dlib)
    cudnn = _cudnn_available() if cuda else False
    detector = face.detector
    notes: List[str] = []

    if detector == "dlib_cnn":
        model = Path(models_dir) / CNN_MODEL
        if not cuda:
            detector = "dlib_hog"
            notes.append("CUDA is not available; the CNN detector needs it, using HOG")
        elif not cudnn:
            detector = "dlib_hog"
            notes.append("cuDNN was not found; the CNN detector needs it, using HOG")
        elif not model.exists():
            detector = "dlib_hog"
            notes.append("CNN model missing at %s, using HOG" % model)

    shape_path = resolve_shape_model(Path(models_dir))
    missing = []
    if shape_path is None:
        missing.append("%s (or legacy %s)" % (SHAPE_MODEL, LEGACY_SHAPE_MODEL))
    if not (Path(models_dir) / FACE_MODEL).exists():
        missing.append(FACE_MODEL)
    if missing:
        notes.append("recognition is disabled, missing %s" % ", ".join(missing))
        return BackendStatus(True, cuda, detector, "; ".join(notes), cudnn)
    if shape_path is not None and shape_path.name == LEGACY_SHAPE_MODEL:
        notes.append("using legacy 68-point landmark model")

    if cuda and detector == "dlib_cnn":
        notes.append("ready on GPU")
    elif cuda:
        notes.append("HOG detection is CPU based; CUDA is available")
    else:
        notes.append("dlib is running on CPU")
    return BackendStatus(
        True,
        cuda,
        detector,
        "; ".join(notes),
        cudnn,
        shape_model=(shape_path.name if shape_path is not None else ""),
    )


def backend_model_id(face: FaceConfig) -> str:
    if face.detector == "insightface":
        from .insightface_backend import insightface_model_id

        return insightface_model_id(face.insightface_model)
    return MODEL_ID


def create_backend(face: FaceConfig, models_dir: Path, device: str = "auto"):
    """Build the configured face backend, importing optional packages lazily."""
    if face.detector == "insightface":
        from .insightface_backend import InsightFaceBackend

        return InsightFaceBackend(
            Path(models_dir),
            model=face.insightface_model,
            device=device,
            det_size=face.insightface_det_size,
            det_thresh=face.insightface_det_thresh,
        )
    return DlibBackend(
        Path(models_dir),
        detector=face.detector,
        device=device,
        max_detect_side=face.max_detect_side,
    )


class DlibBackend:
    model_id = MODEL_ID

    def __init__(
        self,
        models_dir: Path,
        detector: str = "dlib_cnn",
        device: str = "auto",
        max_detect_side: int = 800,
    ) -> None:
        self.models_dir = Path(models_dir)
        self.max_detect_side = int(max_detect_side)
        self._lock = threading.RLock()
        self.status = probe_backend(
            FaceConfig(detector=detector, max_detect_side=max_detect_side),
            self.models_dir,
        )
        self._dlib = None
        self._detector = None
        self._shape = None
        self._net = None
        if not self.status.available or self.status.detector == "none":
            return

        import dlib

        self._dlib = dlib
        if self.status.detector == "dlib_cnn":
            self._detector = dlib.cnn_face_detection_model_v1(
                str(self.models_dir / CNN_MODEL)
            )
        else:
            self._detector = dlib.get_frontal_face_detector()

        shape_path = resolve_shape_model(self.models_dir)
        if shape_path is not None:
            self._shape = dlib.shape_predictor(str(shape_path))
        else:
            log.warning(
                "landmark model missing, embedding is disabled",
                extra={
                    "event": "face.shape_missing",
                    "detail": str(self.models_dir / SHAPE_MODEL),
                },
            )

        face_path = self.models_dir / FACE_MODEL
        if face_path.exists():
            self._net = dlib.face_recognition_model_v1(str(face_path))
        else:
            log.warning(
                "recognition model missing, embedding is disabled",
                extra={"event": "face.model_missing", "detail": str(face_path)},
            )

    @property
    def can_embed(self) -> bool:
        return self._shape is not None and self._net is not None

    def detect(self, image: np.ndarray) -> List[Rect]:
        if self._detector is None or self._dlib is None:
            return []
        with self._lock:
            return self._detect_unlocked(image)

    def _detect_unlocked(self, image: np.ndarray) -> List[Rect]:
        height, width = image.shape[:2]
        scale = min(1.0, float(self.max_detect_side) / float(max(width, height)))
        if scale < 1.0:
            small = cv2.resize(
                image,
                (max(1, int(width * scale)), max(1, int(height * scale))),
                interpolation=cv2.INTER_AREA,
            )
        else:
            small = image
            scale = 1.0

        if self.status.detector == "dlib_cnn":
            found = self._detector(small, 0)
            rectangles = [item.rect for item in found]
        else:
            rectangles = list(self._detector(small, 0))

        result: List[Rect] = []
        small_height, small_width = small.shape[:2]
        for rectangle in rectangles:
            left = max(0, int(rectangle.left() / scale))
            top = max(0, int(rectangle.top() / scale))
            right = min(width, int(rectangle.right() / scale))
            bottom = min(height, int(rectangle.bottom() / scale))
            if right > left and bottom > top:
                result.append((left, top, right - left, bottom - top))
        return result

    def detect_hog(
        self, image: np.ndarray, upsample: int = 0, max_side: Optional[int] = None
    ) -> List[Rect]:
        """CPU HOG detector used as a fallback for small still photos."""
        if self._dlib is None:
            return []
        height, width = image.shape[:2]
        limit = int(max_side) if max_side else max(self.max_detect_side, 1200)
        scale = min(1.0, float(limit) / float(max(width, height, 1)))
        if scale < 1.0:
            small = cv2.resize(
                image,
                (max(1, int(width * scale)), max(1, int(height * scale))),
                interpolation=cv2.INTER_AREA,
            )
        else:
            small = image
        try:
            detector = self._dlib.get_frontal_face_detector()
            rectangles = list(detector(small, int(upsample)))
        except Exception:
            log.exception("HOG face detection failed")
            return []
        result: List[Rect] = []
        for rectangle in rectangles:
            left = max(0, int(rectangle.left() / scale))
            top = max(0, int(rectangle.top() / scale))
            right = min(width, int(rectangle.right() / scale))
            bottom = min(height, int(rectangle.bottom() / scale))
            if right > left and bottom > top:
                result.append((left, top, right - left, bottom - top))
        return result

    def landmarks(self, image: np.ndarray, rect: Rect) -> Optional[np.ndarray]:
        if self._shape is None or self._dlib is None:
            return None
        with self._lock:
            x, y, width, height = rect
            shape = self._shape(
                image, self._dlib.rectangle(x, y, x + width, y + height)
            )
            return np.array(
                [(point.x, point.y) for point in shape.parts()], dtype=np.float32
            )

    def embed(self, image: np.ndarray, rect: Rect) -> Optional[np.ndarray]:
        if not self.can_embed or self._dlib is None:
            return None
        with self._lock:
            return self._embed_unlocked(image, rect)

    def _embed_unlocked(self, image: np.ndarray, rect: Rect) -> Optional[np.ndarray]:
        x, y, width, height = rect
        rectangle = self._dlib.rectangle(x, y, x + width, y + height)
        try:
            shape = self._shape(image, rectangle)
            chip = self._dlib.get_face_chip(image, shape, size=150)
            descriptor = self._net.compute_face_descriptor(chip)
        except Exception:
            log.exception("embedding failed", extra={"event": "face.embed_failed"})
            return None
        vector = np.asarray(descriptor, dtype=np.float32)
        norm = float(np.linalg.norm(vector))
        if norm > 0:
            vector = vector / norm
        return vector

    def embed_batch(
        self, image: np.ndarray, rects: List[Rect]
    ) -> List[Optional[np.ndarray]]:
        """Embed several faces from one frame; dlib uses a safe loop."""
        return [self.embed(image, rect) for rect in rects]
