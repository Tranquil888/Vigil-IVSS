"""Lightweight InsightFace backend built on SCRFD and ArcFace ONNX models.

InsightFace and ONNX Runtime are imported only when a backend is created, so
the rest of Vigil still works without them. Model resolution and probing never
download anything: the runtime points at local files and reports a degraded
status instead of making a network call.
"""

from __future__ import annotations

import contextlib
import io
import logging
import os
import threading
import weakref
from collections import OrderedDict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import cv2
import numpy as np

from ..config.models import FaceConfig
from .backend import BackendStatus, Rect

log = logging.getLogger(__name__)

MODEL_ID_PREFIX = "insightface_"
MAX_CACHE_IMAGES = 4
ARCFACE_DST = np.array(
    [
        [38.29460144042969, 51.6963005065918],
        [73.53179931640625, 51.501399993896484],
        [56.02519989013672, 71.73660278320312],
        [41.54930114746094, 92.3655014038086],
        [70.72989654541016, 92.2041015625],
    ],
    dtype=np.float32,
)


@dataclass(frozen=True)
class ModelPack:
    name: str
    detector: str
    recognizer: str
    detector_min_bytes: int
    recognizer_min_bytes: int
    note: str


PACKS: Dict[str, ModelPack] = {
    "buffalo_s": ModelPack(
        "buffalo_s",
        "det_500m.onnx",
        "w600k_mbf.onnx",
        2_000_000,
        12_000_000,
        "SCRFD-500M + MobileFaceNet, about 16 MB active",
    ),
    "buffalo_sc": ModelPack(
        "buffalo_sc",
        "det_500m.onnx",
        "w600k_mbf.onnx",
        2_000_000,
        12_000_000,
        "SCRFD-500M + MobileFaceNet compact pack, about 16 MB active",
    ),
    "buffalo_l": ModelPack(
        "buffalo_l",
        "det_10g.onnx",
        "w600k_r50.onnx",
        15_000_000,
        160_000_000,
        "SCRFD-10G + ResNet50, about 191 MB active",
    ),
}


@dataclass(frozen=True)
class ProviderChoice:
    providers: List[str]
    ctx_id: int
    used_cuda: bool
    note: str


@dataclass
class LoadedModels:
    detector: Any
    recognizer: Any
    provider: str
    cuda: bool = False
    notes: List[str] = field(default_factory=list)


@dataclass
class _CachedDetection:
    rect: Rect
    kps: Optional[np.ndarray]
    score: float


def _pack_spec(model: str) -> ModelPack:
    try:
        return PACKS[str(model)]
    except KeyError:
        raise ValueError("unknown InsightFace model pack: %s" % model) from None


def insightface_model_id(model: str) -> str:
    _pack_spec(model)
    return MODEL_ID_PREFIX + str(model)


def _insightface_home() -> Path:
    configured = os.environ.get("VIGIL_INSIGHTFACE_HOME")
    if configured:
        return Path(configured).expanduser()
    return Path.home() / ".insightface"


def resolve_model_dir(
    models_dir: Path, model: str = "buffalo_s", home: Optional[Path] = None
) -> Optional[Path]:
    """Find a local model pack without downloading.

    The app models directory wins, then the standard InsightFace cache root
    (``~/.insightface`` unless ``VIGIL_INSIGHTFACE_HOME`` overrides it).
    A complete pack is preferred over a partial one.
    """
    spec = _pack_spec(model)
    root = Path(models_dir).expanduser()
    cache_root = Path(home).expanduser() if home is not None else _insightface_home()
    candidates = (
        root / "insightface" / spec.name,
        root / spec.name,
        root / "models" / spec.name,
        cache_root / "models" / spec.name,
    )
    partial: Optional[Path] = None
    for candidate in candidates:
        if not candidate.is_dir():
            continue
        detector = candidate / spec.detector
        recognizer = candidate / spec.recognizer
        det_ok = detector.is_file() and detector.stat().st_size >= spec.detector_min_bytes
        rec_ok = (
            recognizer.is_file()
            and recognizer.stat().st_size >= spec.recognizer_min_bytes
        )
        if det_ok and rec_ok:
            return candidate
        if (detector.is_file() or recognizer.is_file()) and partial is None:
            partial = candidate
    return partial


def _runtime_modules():
    import insightface  # noqa: F401
    from .ort_runtime import import_onnxruntime

    # Provider runtime libraries (for example OpenVINO) are prepared before
    # ONNX Runtime is imported; the helper also silences dynamic-shape warnings.
    onnxruntime = import_onnxruntime()
    return insightface, onnxruntime


def choose_det_size(width: int, height: int, configured: int) -> int:
    """Pick an SCRFD input side that stays a multiple of 32.

    SCRFD's detector works over a padded square input. Large camera frames use
    the configured side; tiny crops upscale only about 2x so RetinaFace-style
    anchors still find the face (the crop reaches the configured 640 side).
    """
    side = max(160, min(1280, int(configured)))
    side = max(160, (side // 32) * 32)
    longest = max(int(width), int(height))
    if longest <= 0:
        return side
    if longest < 320:
        wanted = ((longest * 2 + 31) // 32) * 32
        return max(160, min(side, wanted))
    return side


_DEVICE_PROVIDERS = {
    "openvino": "OpenVINOExecutionProvider",
    "directml": "DmlExecutionProvider",
    "dml": "DmlExecutionProvider",
    "coreml": "CoreMLExecutionProvider",
    "rocm": "ROCMExecutionProvider",
    "xnnpack": "XNNPACKExecutionProvider",
}


def select_providers(device: str, available: Sequence[str]) -> ProviderChoice:
    value = str(device or "auto").strip().lower()
    available_set = set(str(item) for item in (available or ()))
    if value == "cpu":
        return ProviderChoice(["CPUExecutionProvider"], -1, False, "")
    ctx_id = 0
    if value.startswith("cuda:"):
        try:
            ctx_id = max(0, int(value.split(":", 1)[1]))
        except (TypeError, ValueError):
            ctx_id = 0

    if value in ("auto", "cuda") or value.startswith("cuda:"):
        if "CUDAExecutionProvider" in available_set:
            return ProviderChoice(
                ["CUDAExecutionProvider", "CPUExecutionProvider"],
                ctx_id,
                True,
                "",
            )
        if value != "auto":
            return ProviderChoice(
                ["CPUExecutionProvider"],
                -1,
                False,
                "CUDA was requested but CUDAExecutionProvider is not available; using CPU",
            )
        for candidate in (
            "OpenVINOExecutionProvider",
            "DmlExecutionProvider",
            "CoreMLExecutionProvider",
        ):
            if candidate in available_set:
                return ProviderChoice(
                    [candidate, "CPUExecutionProvider"],
                    -1,
                    False,
                    "CUDA is not available; using %s" % candidate,
                )
        return ProviderChoice(
            ["CPUExecutionProvider"],
            -1,
            False,
            "CUDA is not available; using CPU",
        )

    provider_name = _DEVICE_PROVIDERS.get(value)
    if provider_name is None:
        return ProviderChoice(["CPUExecutionProvider"], -1, False, "")
    if provider_name in available_set:
        return ProviderChoice(
            [provider_name, "CPUExecutionProvider"], -1, False, ""
        )
    return ProviderChoice(
        ["CPUExecutionProvider"],
        -1,
        False,
        "%s was requested but %s is not available; using CPU"
        % (value, provider_name),
    )


def _provider_options(choice: ProviderChoice):
    if not choice.used_cuda:
        return None
    # HEURISTIC avoids the multi-second cuDNN EXHAUSTIVE search on first run
    # while keeping steady-state detection latency close. Multi-stream startup
    # and live backend reloads stay responsive.
    return [
        {
            "device_id": str(choice.ctx_id),
            "cudnn_conv_algo_search": "HEURISTIC",
        },
        {},
    ]


def probe_insightface(
    face: FaceConfig,
    models_dir: Path,
    device: str = "auto",
    home: Optional[Path] = None,
) -> BackendStatus:
    try:
        _insightface, ort = _runtime_modules()
    except Exception as err:
        return BackendStatus(
            False,
            False,
            "none",
            "InsightFace is not installed: %s" % err,
            recognition=False,
        )

    try:
        spec = _pack_spec(face.insightface_model)
    except ValueError as err:
        return BackendStatus(
            False, False, "none", str(err), recognition=False
        )

    pack_dir = resolve_model_dir(models_dir, spec.name, home=home)
    if pack_dir is None:
        return BackendStatus(
            False,
            False,
            "none",
            "InsightFace model pack '%s' not found under %s or the InsightFace cache"
            % (spec.name, Path(models_dir)),
            model=spec.name,
            recognition=False,
        )

    det_path = pack_dir / spec.detector
    rec_path = pack_dir / spec.recognizer
    notes: List[str] = []
    detector_ok = True
    if not det_path.is_file():
        detector_ok = False
        notes.append("detector model missing: %s" % det_path)
    elif det_path.stat().st_size < spec.detector_min_bytes:
        detector_ok = False
        notes.append("detector model too small: %s" % det_path)

    recognition_ok = True
    if not rec_path.is_file():
        recognition_ok = False
        notes.append("recognition is disabled, missing %s" % rec_path)
    elif rec_path.stat().st_size < spec.recognizer_min_bytes:
        recognition_ok = False
        notes.append("recognition is disabled, model too small: %s" % rec_path)

    if not detector_ok:
        return BackendStatus(
            False,
            False,
            "none",
            "; ".join(notes),
            model=spec.name,
            recognition=False,
        )

    try:
        available = ort.get_available_providers()
    except Exception:
        available = ["CPUExecutionProvider"]
    choice = select_providers(device, available)
    if choice.note:
        notes.append(choice.note)
    primary_provider = choice.providers[0]
    if recognition_ok:
        if choice.used_cuda:
            notes.append("ready on GPU via %s" % primary_provider)
        elif primary_provider != "CPUExecutionProvider":
            notes.append("ready via %s" % primary_provider)
        else:
            notes.append("ready on CPU via %s" % primary_provider)
    provider = primary_provider
    return BackendStatus(
        True,
        choice.used_cuda,
        "insightface",
        "; ".join(notes),
        cudnn=choice.used_cuda,
        provider=provider,
        model=spec.name,
        recognition=recognition_ok,
    )


def _load_one_model(
    model_zoo: Any,
    path: Path,
    kind: str,
    attribute: str,
    providers: Sequence[str],
    provider_options: Any,
    ctx_id: int,
    prepare,
) -> Tuple[Any, Optional[str]]:
    """Load one ONNX model, retrying once on CPU if a CUDA session fails."""
    provider_list = list(providers)
    kwargs: Dict[str, Any] = {"providers": provider_list}
    if provider_options is not None:
        kwargs["provider_options"] = provider_options
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            model = model_zoo.get_model(str(path), **kwargs)
            if model is None or not hasattr(model, attribute):
                raise RuntimeError(
                    "model file was not recognized as a %s model" % kind
                )
            prepare(model, int(ctx_id))
        return model, None
    except Exception as primary:
        if (
            "CPUExecutionProvider" not in provider_list
            or provider_list[0] == "CPUExecutionProvider"
        ):
            raise
        failed_provider = provider_list[0]
        log.warning(
            "InsightFace %s %s load failed; retrying on CPU: %s",
            kind,
            failed_provider,
            primary,
        )
        with contextlib.redirect_stdout(io.StringIO()):
            model = model_zoo.get_model(
                str(path), providers=["CPUExecutionProvider"]
            )
            if model is None or not hasattr(model, attribute):
                raise RuntimeError(
                    "model file was not recognized as a %s model" % kind
                )
            prepare(model, -1)
        return model, "%s %s load failed; retried on CPU: %s" % (
            failed_provider,
            kind,
            primary,
        )


def _load_models(
    pack_dir: Path,
    spec: ModelPack,
    providers: Sequence[str],
    provider_options: Any,
    ctx_id: int,
    det_size: int,
    det_thresh: float,
    load_recognizer: bool = True,
) -> LoadedModels:
    from insightface import model_zoo

    side = max(160, (int(det_size) // 32) * 32)
    notes: List[str] = []

    def prepare_detector(model, device_id):
        model.prepare(
            ctx_id=device_id,
            input_size=(side, side),
            det_thresh=float(det_thresh),
        )

    detector, detector_note = _load_one_model(
        model_zoo,
        Path(pack_dir) / spec.detector,
        "detector",
        "detect",
        providers,
        provider_options,
        ctx_id,
        prepare_detector,
    )
    if detector_note:
        notes.append(detector_note)

    recognizer = None
    if load_recognizer:
        rec_providers = (
            ["CPUExecutionProvider"]
            if detector_note
            else list(providers)
        )
        rec_options = None if detector_note else provider_options
        rec_ctx = -1 if detector_note else int(ctx_id)

        def prepare_recognizer(model, device_id):
            model.prepare(ctx_id=device_id)

        try:
            recognizer, rec_note = _load_one_model(
                model_zoo,
                Path(pack_dir) / spec.recognizer,
                "recognition",
                "get_feat",
                rec_providers,
                rec_options,
                rec_ctx,
                prepare_recognizer,
            )
            if rec_note:
                notes.append(rec_note)
        except Exception as err:
            notes.append("recognition model failed to load: %s" % err)
            log.exception(
                "InsightFace recognition model failed to load",
                extra={
                    "event": "face.model_load_failed",
                    "detail": spec.recognizer,
                },
            )

    def primary(providers: Sequence[str]) -> str:
        for item in providers:
            if item != "CPUExecutionProvider":
                return str(item)
        return "CPUExecutionProvider"

    det_provider = primary(detector.session.get_providers())
    rec_provider = primary(recognizer.session.get_providers()) if recognizer else None
    if rec_provider is None or det_provider == rec_provider:
        provider = det_provider
        cuda = det_provider == "CUDAExecutionProvider"
    elif recognizer is not None and det_provider != rec_provider:
        provider = "mixed"
        cuda = False
    else:
        provider = "CPUExecutionProvider"
        cuda = False
    return LoadedModels(
        detector=detector,
        recognizer=recognizer,
        provider=provider,
        cuda=cuda,
        notes=notes,
    )


def _warmup(
    detector: Any,
    recognizer: Any,
    det_size: int,
    det_thresh: float,
) -> None:
    """Run one dummy pass so the first real frame does not pay CUDA plan cost."""
    try:
        side = max(160, (int(det_size) // 32) * 32)
        dummy = np.zeros((side, side, 3), dtype=np.uint8)
        detector.detect(dummy, input_size=(side, side), max_num=0, metric="default")
        if recognizer is not None:
            rec_size = int(getattr(recognizer, "input_size", (112, 112))[0])
            crop = np.zeros((rec_size, rec_size, 3), dtype=np.uint8)
            recognizer.get_feat([crop])
    except Exception:
        log.warning("InsightFace warmup failed", exc_info=True)


def arcface_template(size: int = 112) -> np.ndarray:
    size = int(size)
    if size % 112 == 0:
        ratio = float(size) / 112.0
        diff_x = 0.0
    elif size % 128 == 0:
        ratio = float(size) / 128.0
        diff_x = 8.0 * ratio
    else:
        ratio = float(size) / 112.0
        diff_x = 0.0
    points = ARCFACE_DST * ratio
    points[:, 0] += diff_x
    return points.astype(np.float32)


def alignment_matrix(landmarks: np.ndarray, size: int = 112) -> np.ndarray:
    src = np.asarray(landmarks, dtype=np.float32).reshape(5, 2)
    dst = arcface_template(size)
    src_mean = src.mean(axis=0)
    dst_mean = dst.mean(axis=0)
    src_c = src - src_mean
    dst_c = dst - dst_mean
    denom = float(np.sum(src_c * src_c))
    if denom <= 1e-12:
        return np.array([[1.0, 0.0, 0.0], [0.0, 1.0, 0.0]], dtype=np.float32)
    a = float(
        np.sum(src_c[:, 0] * dst_c[:, 0] + src_c[:, 1] * dst_c[:, 1]) / denom
    )
    b = float(
        np.sum(src_c[:, 0] * dst_c[:, 1] - src_c[:, 1] * dst_c[:, 0]) / denom
    )
    tx = float(dst_mean[0] - (a * src_mean[0] - b * src_mean[1]))
    ty = float(dst_mean[1] - (b * src_mean[0] + a * src_mean[1]))
    return np.array([[a, -b, tx], [b, a, ty]], dtype=np.float32)


def align_face(image: np.ndarray, landmarks: np.ndarray, size: int = 112) -> np.ndarray:
    matrix = alignment_matrix(landmarks, size)
    return cv2.warpAffine(
        image,
        matrix,
        (int(size), int(size)),
        flags=cv2.INTER_LINEAR,
        borderValue=0.0,
    )


def _ensure_bgr(image: np.ndarray) -> np.ndarray:
    if image.ndim == 2:
        return cv2.cvtColor(image, cv2.COLOR_GRAY2BGR)
    if image.ndim == 3 and image.shape[2] == 4:
        return cv2.cvtColor(image, cv2.COLOR_BGRA2BGR)
    if image.ndim == 3 and image.shape[2] == 1:
        return cv2.cvtColor(image, cv2.COLOR_GRAY2BGR)
    return image


def _iou(first: Rect, second: Rect) -> float:
    ax, ay, aw, ah = first
    bx, by, bw, bh = second
    left = max(ax, bx)
    top = max(ay, by)
    right = min(ax + aw, bx + bw)
    bottom = min(ay + ah, by + bh)
    if right <= left or bottom <= top:
        return 0.0
    overlap = float((right - left) * (bottom - top))
    union = float(aw * ah + bw * bh) - overlap
    return overlap / union if union > 0 else 0.0


class InsightFaceBackend:
    """Face detection + recognition with lightweight InsightFace ONNX packs."""

    def __init__(
        self,
        models_dir: Path,
        model: str = "buffalo_s",
        device: str = "auto",
        det_size: int = 640,
        det_thresh: float = 0.5,
        warmup: bool = True,
    ) -> None:
        self.models_dir = Path(models_dir)
        self.model = str(model)
        self.model_id = insightface_model_id(self.model)
        self.spec = _pack_spec(self.model)
        self.det_size = max(160, min(1280, int(det_size)))
        self.det_thresh = float(det_thresh)
        self._lock = threading.RLock()
        self._cache: "OrderedDict[int, Tuple[Any, List[_CachedDetection]]]" = (
            OrderedDict()
        )
        self._detector = None
        self._recognizer = None
        self.status = BackendStatus(
            False,
            False,
            "none",
            "InsightFace backend was not initialized",
            model=self.model,
            recognition=False,
        )

        face = FaceConfig(detector="insightface", insightface_model=self.model)
        probe = probe_insightface(face, self.models_dir, device=device)
        if not probe.available or probe.detector == "none":
            self.status = probe
            return

        try:
            _insightface, ort = _runtime_modules()
            choice = select_providers(device, ort.get_available_providers())
        except Exception as err:
            log.exception("could not initialize ONNX Runtime for InsightFace")
            self.status = BackendStatus(
                False,
                False,
                "none",
                "InsightFace runtime failed: %s" % err,
                model=self.model,
                recognition=False,
            )
            return

        pack_dir = resolve_model_dir(self.models_dir, self.model)
        if pack_dir is None:
            self.status = probe
            return
        try:
            loaded = _load_models(
                pack_dir,
                self.spec,
                choice.providers,
                _provider_options(choice),
                choice.ctx_id,
                self.det_size,
                self.det_thresh,
                load_recognizer=probe.recognition,
            )
        except Exception as err:
            log.exception(
                "InsightFace models failed to load",
                extra={"event": "face.model_load_failed", "detail": self.model},
            )
            self.status = BackendStatus(
                False,
                False,
                "none",
                "InsightFace models failed to load: %s" % err,
                model=self.model,
                recognition=False,
            )
            return

        self._detector = loaded.detector
        self._recognizer = loaded.recognizer
        notes = list(loaded.notes)
        if not probe.recognition:
            notes.append(probe.reason)
        if loaded.cuda:
            notes.append("ready on GPU via %s" % loaded.provider)
        elif loaded.provider == "mixed":
            notes.append(
                "running with mixed ONNX Runtime providers (CUDA + CPU)"
            )
        elif choice.used_cuda:
            notes.append("CUDA provider failed to initialize; running on CPU")
        else:
            notes.append("ready on CPU via %s" % loaded.provider)
        self.status = BackendStatus(
            True,
            loaded.cuda,
            "insightface",
            "; ".join(notes),
            cudnn=loaded.cuda,
            provider=loaded.provider,
            model=self.model,
            recognition=self.can_embed,
        )

        if warmup and self._detector is not None:
            _warmup(
                self._detector,
                self._recognizer,
                self.det_size,
                self.det_thresh,
            )

    @property
    def can_embed(self) -> bool:
        return self._recognizer is not None

    def close(self) -> None:
        with self._lock:
            self._cache.clear()
            self._detector = None
            self._recognizer = None

    def detect(self, image: np.ndarray) -> List[Rect]:
        if self._detector is None or image is None or getattr(image, "size", 0) == 0:
            return []
        with self._lock:
            if self._detector is None:
                return []
            height, width = image.shape[:2]
            if width < 2 or height < 2:
                return []
            side = choose_det_size(width, height, self.det_size)
            boxes, kpss = self._run_detector(image, side)
            detections = self._parse_detections(boxes, kpss, width, height)
            self._remember(image, detections)
            return [item.rect for item in detections]

    def _run_detector(self, image: np.ndarray, side: int):
        bgr = _ensure_bgr(image)
        return self._detector.detect(
            bgr,
            input_size=(side, side),
            max_num=0,
            metric="default",
        )

    @staticmethod
    def _parse_detections(
        boxes,
        kpss,
        width: int,
        height: int,
        offset_x: int = 0,
        offset_y: int = 0,
    ) -> List[_CachedDetection]:
        boxes = np.asarray(boxes, dtype=np.float32) if boxes is not None else None
        if boxes is None or boxes.size == 0:
            return []
        boxes = boxes.reshape(-1, boxes.shape[-1])
        detections: List[_CachedDetection] = []
        for index in range(boxes.shape[0]):
            x1, y1, x2, y2 = [float(value) for value in boxes[index, :4]]
            left = max(0, min(width, int(round(x1)) + offset_x))
            top = max(0, min(height, int(round(y1)) + offset_y))
            right = max(0, min(width, int(round(x2)) + offset_x))
            bottom = max(0, min(height, int(round(y2)) + offset_y))
            if right <= left or bottom <= top:
                continue
            kps = None
            if kpss is not None:
                try:
                    raw = np.asarray(kpss[index], dtype=np.float32).reshape(-1, 2)
                    if raw.shape[0] >= 5:
                        kps = raw[:5].copy()
                        kps[:, 0] += offset_x
                        kps[:, 1] += offset_y
                except (IndexError, ValueError):
                    kps = None
            score = float(boxes[index, 4]) if boxes.shape[1] >= 5 else 1.0
            detections.append(
                _CachedDetection(
                    rect=(left, top, right - left, bottom - top),
                    kps=kps,
                    score=score,
                )
            )
        return detections

    def _landmarks_in_region(
        self, image: np.ndarray, rect: Rect
    ) -> Optional[np.ndarray]:
        height, width = image.shape[:2]
        x, y, w, h = [int(value) for value in rect]
        pad_x = max(8, int(w * 0.5))
        pad_y = max(8, int(h * 0.5))
        left = max(0, x - pad_x)
        top = max(0, y - pad_y)
        right = min(width, x + w + pad_x)
        bottom = min(height, y + h + pad_y)
        if right - left < 2 or bottom - top < 2:
            return None
        crop = image[top:bottom, left:right]
        side = choose_det_size(right - left, bottom - top, self.det_size)
        boxes, kpss = self._run_detector(crop, side)
        detections = self._parse_detections(
            boxes,
            kpss,
            width,
            height,
            offset_x=left,
            offset_y=top,
        )
        if not detections:
            return None
        best = max(detections, key=lambda item: _iou(item.rect, rect))
        if _iou(best.rect, rect) <= 0.0:
            rect_cx = x + w / 2.0
            rect_cy = y + h / 2.0
            best = min(
                detections,
                key=lambda item: (
                    (item.rect[0] + item.rect[2] / 2.0 - rect_cx) ** 2
                    + (item.rect[1] + item.rect[3] / 2.0 - rect_cy) ** 2
                ),
            )
        return best.kps

    def embed(self, image: np.ndarray, rect: Rect) -> Optional[np.ndarray]:
        if not self.can_embed or image is None or getattr(image, "size", 0) == 0:
            return None
        with self._lock:
            if self._recognizer is None:
                return None
            cached_entry = self._cached_entry(image)
            if cached_entry is None:
                self.detect(image)
                cached_entry = self._cached_entry(image)
            cached = cached_entry or []
            kps = None
            if cached:
                best = max(cached, key=lambda item: _iou(item.rect, rect))
                if best.kps is not None and _iou(best.rect, rect) > 0.0:
                    kps = best.kps
            if kps is None:
                try:
                    kps = self._landmarks_in_region(image, rect)
                except Exception:
                    log.exception(
                        "InsightFace landmark recovery failed",
                        extra={"event": "face.detect_failed"},
                    )
                    kps = None
            if kps is None:
                return None
            try:
                bgr = _ensure_bgr(image)
                rec_size = int(getattr(self._recognizer, "input_size", (112, 112))[0])
                crop = align_face(bgr, kps, rec_size)
                features = self._recognizer.get_feat([crop])
                vector = np.asarray(features, dtype=np.float32).reshape(-1)
                norm = float(np.linalg.norm(vector))
                if not np.isfinite(norm) or norm <= 1e-12:
                    return None
                return (vector / norm).astype(np.float32)
            except Exception:
                log.exception(
                    "InsightFace embedding failed",
                    extra={"event": "face.embed_failed"},
                )
                return None

    def embed_batch(
        self, image: np.ndarray, rects: List[Rect]
    ) -> List[Optional[np.ndarray]]:
        """Align all faces and run one recognizer batch call."""
        results: List[Optional[np.ndarray]] = [None] * len(rects)
        if (
            not self.can_embed
            or image is None
            or getattr(image, "size", 0) == 0
            or not rects
        ):
            return results
        with self._lock:
            if self._recognizer is None:
                return results
            cached_entry = self._cached_entry(image)
            if cached_entry is None:
                self.detect(image)
                cached_entry = self._cached_entry(image)
            cached = cached_entry or []
            bgr = _ensure_bgr(image)
            rec_size = int(getattr(self._recognizer, "input_size", (112, 112))[0])
            crops = []
            crop_indices = []
            for index, rect in enumerate(rects):
                kps = None
                if cached:
                    best = max(cached, key=lambda item: _iou(item.rect, rect))
                    if best.kps is not None and _iou(best.rect, rect) > 0.0:
                        kps = best.kps
                if kps is None:
                    try:
                        kps = self._landmarks_in_region(image, rect)
                    except Exception:
                        log.exception(
                            "InsightFace landmark recovery failed",
                            extra={"event": "face.detect_failed"},
                        )
                        kps = None
                if kps is None:
                    continue
                try:
                    crops.append(align_face(bgr, kps, rec_size))
                    crop_indices.append(index)
                except Exception:
                    log.exception(
                        "InsightFace alignment failed",
                        extra={"event": "face.embed_failed"},
                    )
            if not crops:
                return results
            try:
                features = np.asarray(
                    self._recognizer.get_feat(crops), dtype=np.float32
                )
                if features.ndim == 1 and len(crops) == 1:
                    features = features.reshape(1, -1)
                for row, index in enumerate(crop_indices):
                    if row >= len(features):
                        break
                    vector = np.asarray(features[row], dtype=np.float32).reshape(-1)
                    norm = float(np.linalg.norm(vector))
                    if not np.isfinite(norm) or norm <= 1e-12:
                        continue
                    results[index] = (vector / norm).astype(np.float32)
            except Exception:
                log.exception(
                    "InsightFace batch embedding failed",
                    extra={"event": "face.embed_failed"},
                )
                # Fall back per face so one bad crop does not lose all faces.
                for index, rect in enumerate(rects):
                    try:
                        results[index] = self.embed(image, rect)
                    except Exception:
                        results[index] = None
            return results

    def _remember(self, image: np.ndarray, detections: List[_CachedDetection]) -> None:
        key = id(image)
        try:
            reference = weakref.ref(image)
        except TypeError:
            return
        self._cache.pop(key, None)
        self._cache[key] = (reference, detections)
        while len(self._cache) > MAX_CACHE_IMAGES:
            self._cache.popitem(last=False)

    def _cached_entry(
        self, image: np.ndarray
    ) -> Optional[List[_CachedDetection]]:
        key = id(image)
        entry = self._cache.get(key)
        if entry is None:
            return None
        reference, detections = entry
        if reference() is image:
            self._cache.move_to_end(key)
            return detections
        self._cache.pop(key, None)
        return None