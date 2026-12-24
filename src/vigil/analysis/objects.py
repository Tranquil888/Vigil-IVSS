"""Optional ONNX object detector and person gate.

No weights are bundled. Missing Onnx Runtime or model files disable only
object detection; motion and face recognition continue.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

import cv2
import numpy as np

from ..config.models import DetectionConfig

Rect = Tuple[int, int, int, int]
log = logging.getLogger(__name__)

# COCO category ids used by common SSD MobileNet ONNX exports (1-based; 0 is
# also treated as person for exports that remap labels to zero-based).
COCO_LABELS: Dict[int, str] = {
    0: "person",
    1: "person",
    2: "bicycle",
    3: "car",
    4: "motorcycle",
    5: "airplane",
    6: "bus",
    7: "train",
    8: "truck",
    9: "boat",
    10: "traffic light",
    11: "fire hydrant",
    12: "stop sign",
    13: "parking meter",
    14: "bench",
    15: "bird",
    16: "cat",
    17: "dog",
    18: "horse",
    19: "sheep",
    20: "cow",
    21: "elephant",
    22: "bear",
    23: "zebra",
    24: "giraffe",
    25: "backpack",
    26: "umbrella",
    27: "handbag",
    28: "tie",
    29: "suitcase",
}

_VEHICLES = frozenset(
    {"bicycle", "car", "motorcycle", "bus", "train", "truck", "vehicle"}
)
_ANIMALS = frozenset(
    {
        "bird",
        "cat",
        "dog",
        "horse",
        "sheep",
        "cow",
        "elephant",
        "bear",
        "zebra",
        "giraffe",
        "animal",
    }
)
_PACKAGES = frozenset({"backpack", "handbag", "suitcase", "package", "box"})


@dataclass
class ObjectDetection:
    label: str
    score: float
    rect: Rect

    def as_dict(self) -> Dict[str, Any]:
        return {
            "label": self.label,
            "score": float(self.score),
            "rect": tuple(int(value) for value in self.rect),
        }


@dataclass
class ObjectDetectorStatus:
    available: bool
    reason: str
    provider: str = ""
    model: str = ""
    labels: Tuple[str, ...] = ()


def event_label_for(label: str) -> str:
    value = str(label or "").strip().lower()
    if value == "person":
        return "person"
    if value in _VEHICLES:
        return "vehicle"
    if value in _ANIMALS:
        return "animal"
    if value in _PACKAGES:
        return "package"
    return "object"


def _iou(first: Rect, second: Rect) -> float:
    ax, ay, aw, ah = first
    bx, by, bw, bh = second
    left = max(ax, bx)
    top = max(ay, by)
    right = min(ax + aw, bx + bw)
    bottom = min(ay + ah, by + bh)
    overlap = max(0, right - left) * max(0, bottom - top)
    if overlap <= 0:
        return 0.0
    union = aw * ah + bw * bh - overlap
    return overlap / float(union) if union > 0 else 0.0


def _nms(items: List[ObjectDetection], iou_limit: float) -> List[ObjectDetection]:
    ordered = sorted(items, key=lambda item: item.score, reverse=True)
    kept: List[ObjectDetection] = []
    for item in ordered:
        if any(
            other.label == item.label and _iou(other.rect, item.rect) > iou_limit
            for other in kept
        ):
            continue
        kept.append(item)
    return kept


def _clamp_rect(
    x1: float, y1: float, x2: float, y2: float, width: int, height: int
) -> Optional[Rect]:
    left = int(round(max(0.0, min(float(width), x1))))
    top = int(round(max(0.0, min(float(height), y1))))
    right = int(round(max(0.0, min(float(width), x2))))
    bottom = int(round(max(0.0, min(float(height), y2))))
    if right - left < 2 or bottom - top < 2:
        return None
    return (left, top, right - left, bottom - top)


class ObjectDetector:
    def __init__(
        self,
        config: DetectionConfig,
        model_path: Optional[Path] = None,
        *,
        provider: Optional[str] = None,
        session_factory: Optional[Callable[[str, List[str]], Any]] = None,
    ) -> None:
        self.config = config
        self.model_path = Path(model_path) if model_path else (
            Path(config.model_path).expanduser() if config.model_path else None
        )
        self.provider = str(provider or getattr(config, "provider", "") or "auto")
        self._session = None
        self._input_name = "images"
        self._meta: Dict[str, float] = {}
        self.status = ObjectDetectorStatus(False, "object detection is disabled")
        if not config.enabled:
            return
        if self.model_path is None or not self.model_path.is_file():
            self.status = ObjectDetectorStatus(
                False,
                "object model file is not configured or missing: %s"
                % (self.model_path or config.model),
                model=config.model,
            )
            return
        try:
            self._init_session(session_factory)
        except Exception as err:
            self.status = ObjectDetectorStatus(
                False,
                "could not load object detector: %s" % err,
                model=config.model,
            )
            log.warning(
                "object detector unavailable",
                extra={"event": "objects.unavailable", "detail": str(err)},
            )
            return
        self.status = ObjectDetectorStatus(
            True,
            "ready",
            provider=self._actual_provider,
            model=config.model,
            labels=tuple(config.objects),
        )

    def _init_session(self, session_factory) -> None:
        if session_factory is not None:
            session = session_factory(str(self.model_path), [self.provider])
            self._actual_provider = self.provider
            self._session = session
        else:
            import onnxruntime as ort

            available = list(ort.get_available_providers())
            requested = self.provider if self.provider != "auto" else "cuda"
            chosen = "CPUExecutionProvider"
            if self.provider == "auto":
                for candidate in (
                    "CUDAExecutionProvider",
                    "OpenVINOExecutionProvider",
                    "DmlExecutionProvider",
                    "CoreMLExecutionProvider",
                ):
                    if candidate in available:
                        chosen = candidate
                        break
            else:
                for candidate in available:
                    if candidate.lower() == requested.lower() or candidate.lower().startswith(
                        requested.lower()
                    ):
                        chosen = candidate
                        break
            providers = [chosen]
            if "CPUExecutionProvider" in available and chosen != "CPUExecutionProvider":
                providers.append("CPUExecutionProvider")
            session = ort.InferenceSession(
                str(self.model_path), providers=providers
            )
            self._session = session
        actual = []
        try:
            actual = list(self._session.get_providers())
        except Exception:
            actual = []
        self._actual_provider = actual[0] if actual else self.provider
        try:
            inputs = self._session.get_inputs()
            if inputs:
                self._input_name = getattr(inputs[0], "name", "images") or "images"
        except Exception:
            self._input_name = "images"

    @property
    def available(self) -> bool:
        return bool(self.status.available and self._session is not None)

    def _preprocess(self, image: np.ndarray) -> np.ndarray:
        size = int(self.config.input_size)
        height, width = image.shape[:2]
        scale = min(size / float(width), size / float(height))
        new_width = max(1, int(round(width * scale)))
        new_height = max(1, int(round(height * scale)))
        resized = cv2.resize(image, (new_width, new_height), interpolation=cv2.INTER_LINEAR)
        canvas = np.zeros((size, size, 3), dtype=np.uint8)
        pad_x = (size - new_width) // 2
        pad_y = (size - new_height) // 2
        canvas[pad_y : pad_y + new_height, pad_x : pad_x + new_width] = resized
        rgb = cv2.cvtColor(canvas, cv2.COLOR_BGR2RGB)
        blob = np.transpose(rgb.astype(np.float32) / 255.0, (2, 0, 1))
        blob = np.expand_dims(blob, axis=0)
        self._meta = {
            "scale": float(scale),
            "pad_x": float(pad_x),
            "pad_y": float(pad_y),
            "size": float(size),
            "width": float(width),
            "height": float(height),
        }
        return blob

    def detect(self, image: np.ndarray) -> List[ObjectDetection]:
        if not self.available or image is None or getattr(image, "size", 0) == 0:
            return []
        try:
            blob = self._preprocess(image)
            outputs = self._session.run(None, {self._input_name: blob})
            return self.decode(outputs)
        except Exception:
            log.exception("object detection failed", extra={"event": "objects.detect_failed"})
            return []

    def decode(self, outputs: Any) -> List[ObjectDetection]:
        height = int(self._meta.get("height") or 0)
        width = int(self._meta.get("width") or 0)
        if height <= 0 or width <= 0:
            return []
        raw = self._extract_outputs(outputs)
        detections: List[ObjectDetection] = []
        minimum = float(self.config.min_score)
        allowed = {str(label).lower() for label in self.config.objects}
        for label_id, score, box in raw:
            if score < minimum:
                continue
            label = COCO_LABELS.get(int(label_id), "class_%d" % int(label_id))
            if allowed and label not in allowed:
                continue
            ymin, xmin, ymax, xmax = box
            # Most exported detectors emit normalized yxyx boxes. Raw input
            # pixel boxes are also accepted when coordinates exceed 1.5.
            if max(abs(ymin), abs(xmin), abs(ymax), abs(xmax)) > 1.5:
                size = max(1.0, float(self._meta.get("size") or self.config.input_size))
                ymin, xmin, ymax, xmax = (
                    ymin / size,
                    xmin / size,
                    ymax / size,
                    xmax / size,
                )
            scale = max(1e-6, float(self._meta.get("scale") or 1.0))
            pad_x = float(self._meta.get("pad_x") or 0.0)
            pad_y = float(self._meta.get("pad_y") or 0.0)
            size = float(self._meta.get("size") or self.config.input_size)
            x1 = (xmin * size - pad_x) / scale
            x2 = (xmax * size - pad_x) / scale
            y1 = (ymin * size - pad_y) / scale
            y2 = (ymax * size - pad_y) / scale
            rect = _clamp_rect(x1, y1, x2, y2, width, height)
            if rect is None:
                continue
            detections.append(
                ObjectDetection(label=label, score=float(score), rect=rect)
            )
        return _nms(detections, float(self.config.nms_iou))[:200]

    @staticmethod
    def _extract_outputs(outputs: Any) -> List[Tuple[int, float, Tuple[float, float, float, float]]]:
        rows: List[Tuple[int, float, Tuple[float, float, float, float]]] = []
        if isinstance(outputs, dict):
            boxes = outputs.get("detection_boxes")
            scores = outputs.get("detection_scores")
            classes = outputs.get("detection_classes")
            if boxes is None or scores is None or classes is None:
                return rows
            boxes_arr = np.asarray(boxes).reshape(-1, 4)
            scores_arr = np.asarray(scores).reshape(-1)
            classes_arr = np.asarray(classes).reshape(-1)
            for index in range(min(len(boxes_arr), len(scores_arr), len(classes_arr))):
                rows.append(
                    (
                        int(round(float(classes_arr[index]))),
                        float(scores_arr[index]),
                        tuple(float(value) for value in boxes_arr[index]),
                    )
                )
            return rows
        if isinstance(outputs, (list, tuple)):
            if len(outputs) >= 4 and np.asarray(outputs[0]).reshape(-1, 4).shape[0] == np.asarray(outputs[1]).reshape(-1).shape[0]:
                boxes_arr = np.asarray(outputs[0]).reshape(-1, 4)
                scores_arr = np.asarray(outputs[1]).reshape(-1)
                classes_arr = np.asarray(outputs[2]).reshape(-1)
                for index in range(min(len(boxes_arr), len(scores_arr), len(classes_arr))):
                    rows.append(
                        (
                            int(round(float(classes_arr[index]))),
                            float(scores_arr[index]),
                            tuple(float(value) for value in boxes_arr[index]),
                        )
                    )
                return rows
            if len(outputs) == 1:
                outputs = outputs[0]
            else:
                outputs = outputs[0]
        array = np.asarray(outputs)
        if array.ndim == 1 and array.size >= 7:
            array = array.reshape(1, -1)
        if array.ndim >= 2 and array.shape[-1] >= 7:
            flat = array.reshape(-1, array.shape[-1])
            for row in flat:
                values = [float(value) for value in row[:7]]
                # OpenCV SSD: [image_id, label, conf, xmin, ymin, xmax, ymax]
                if (
                    0.0 <= values[2] <= 1.0
                    and float(values[1]).is_integer()
                    and 1 <= values[1] <= 100
                ):
                    rows.append(
                        (
                            int(round(values[1])),
                            values[2],
                            (values[4], values[3], values[6], values[5]),
                        )
                    )
                # TF-style: [image_id, ymin, xmin, ymax, xmax, conf, class]
                elif 0.0 <= values[5] <= 1.0 and 1 <= values[6] <= 100:
                    rows.append(
                        (
                            int(round(values[6])),
                            values[5],
                            (values[1], values[2], values[3], values[4]),
                        )
                    )
        elif array.ndim >= 2 and array.shape[-1] == 6:
            flat = array.reshape(-1, 6)
            for row in flat:
                values = [float(value) for value in row]
                rows.append(
                    (
                        int(round(values[0])),
                        values[1],
                        (values[3], values[2], values[5], values[4]),
                    )
                )
        return rows


def person_gate(
    face_rects: Sequence[Rect],
    detections: Iterable[Any],
    *,
    labels: Sequence[str] = ("person",),
    min_overlap: float = 0.25,
) -> List[Rect]:
    """Keep face rects supported by a person detection box."""
    wanted = {str(label).lower() for label in labels}
    persons: List[Rect] = []
    for item in detections:
        if isinstance(item, ObjectDetection):
            label = item.label
            rect = item.rect
        elif isinstance(item, dict):
            label = str(item.get("label") or "")
            rect = tuple(item.get("rect") or ())
        else:
            label = str(getattr(item, "label", ""))
            rect = tuple(getattr(item, "rect", ()) or ())
        if label.lower() not in wanted or len(rect) < 4:
            continue
        persons.append(tuple(int(value) for value in rect[:4]))
    if not persons:
        return []
    result: List[Rect] = []
    for face in face_rects:
        fx, fy, fw, fh = [int(value) for value in face]
        face_area = max(1, fw * fh)
        center_x = fx + fw / 2.0
        center_y = fy + fh / 2.0
        keep = False
        for px, py, pw, ph in persons:
            left = max(fx, px)
            top = max(fy, py)
            right = min(fx + fw, px + pw)
            bottom = min(fy + fh, py + ph)
            overlap = max(0, right - left) * max(0, bottom - top)
            if overlap / float(face_area) >= min_overlap:
                keep = True
                break
            if px <= center_x <= px + pw and py <= center_y <= py + ph:
                keep = True
                break
        if keep:
            result.append((fx, fy, fw, fh))
    return result
