"""Optional ONNX object detector and person gate.

No weights are bundled. Missing Onnx Runtime or model files disable only
object detection; motion and face recognition continue.
"""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass, replace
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
    30: "frisbee",
    31: "skis",
    32: "snowboard",
    33: "sports ball",
    34: "kite",
    35: "baseball bat",
    36: "baseball glove",
    37: "skateboard",
    38: "surfboard",
    39: "tennis racket",
    40: "bottle",
    41: "wine glass",
    42: "cup",
    43: "fork",
    44: "knife",
    45: "spoon",
    46: "bowl",
    47: "banana",
    48: "apple",
    49: "sandwich",
    50: "orange",
    51: "broccoli",
    52: "carrot",
    53: "hot dog",
    54: "pizza",
    55: "donut",
    56: "cake",
    57: "chair",
    58: "couch",
    59: "potted plant",
    60: "bed",
    61: "dining table",
    62: "toilet",
    63: "tv",
    64: "laptop",
    65: "mouse",
    66: "remote",
    67: "keyboard",
    68: "cell phone",
    69: "microwave",
    70: "oven",
    71: "toaster",
    72: "sink",
    73: "refrigerator",
    74: "book",
    75: "clock",
    76: "vase",
    77: "scissors",
    78: "teddy bear",
    79: "hair drier",
    80: "toothbrush",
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


@dataclass
class ObjectTrack:
    id: int
    label: str
    rect: Rect
    first_seen: float
    last_seen: float
    observations: int = 1

    def as_dict(self) -> Dict[str, Any]:
        return {
            "object_track_id": self.id,
            "label": self.label,
            "rect": list(self.rect),
            "first_seen": self.first_seen,
            "last_seen": self.last_seen,
            "observations": self.observations,
        }


class ObjectTracker:
    """Small per-camera, class-aware IoU tracker for object events.

    Detection labels never merge across classes, stable ids follow an object
    across frames, and stale tracks are closed explicitly after a time gap.
    """

    def __init__(self, iou_threshold: float = 0.3, max_gap_s: float = 1.0) -> None:
        self.iou_threshold = float(iou_threshold)
        self.max_gap_s = float(max_gap_s)
        self._tracks: Dict[str, Dict[int, ObjectTrack]] = {}
        self._next_id = 1

    def update(
        self,
        camera_id: str,
        detections: Sequence[ObjectDetection],
        now: float,
    ) -> List[ObjectTrack]:
        camera = str(camera_id)
        tracks = self._tracks.setdefault(camera, {})
        now = float(now)
        candidates = []
        for detection_index, detection in enumerate(detections):
            for track in tracks.values():
                if track.label != detection.label:
                    continue
                overlap = _iou(detection.rect, track.rect)
                if overlap >= self.iou_threshold:
                    candidates.append((overlap, detection_index, track.id))
        candidates.sort(reverse=True)
        matched_detections = set()
        matched_tracks = set()
        assignments: Dict[int, ObjectTrack] = {}
        for overlap, detection_index, track_id in candidates:
            if detection_index in matched_detections or track_id in matched_tracks:
                continue
            detection = detections[detection_index]
            track = tracks[track_id]
            track.rect = detection.rect
            track.last_seen = now
            track.observations += 1
            matched_detections.add(detection_index)
            matched_tracks.add(track_id)
            assignments[detection_index] = track
        for detection_index, detection in enumerate(detections):
            if detection_index in assignments:
                continue
            track = ObjectTrack(
                id=self._next_id,
                label=detection.label,
                rect=detection.rect,
                first_seen=now,
                last_seen=now,
                observations=1,
            )
            self._next_id += 1
            tracks[track.id] = track
            assignments[detection_index] = track
        return [replace(assignments[index]) for index in range(len(detections))]

    def close_stale(self, camera_id: Any, now: Optional[float] = None) -> List[ObjectTrack]:
        if now is None:
            # Compatibility: close across all cameras at timestamp camera_id.
            stamp = float(camera_id)
            closed: List[ObjectTrack] = []
            for camera in list(self._tracks):
                closed.extend(self._close_camera(camera, stamp))
            return closed
        return self._close_camera(str(camera_id), float(now))

    def _close_camera(self, camera: str, now: float) -> List[ObjectTrack]:
        tracks = self._tracks.get(camera, {})
        stale = [
            track
            for track in tracks.values()
            if now - track.last_seen > self.max_gap_s
        ]
        for track in stale:
            tracks.pop(track.id, None)
        return [replace(track) for track in stale]

    def close_all(self, camera_id: Optional[str] = None) -> List[ObjectTrack]:
        if camera_id is not None:
            closed = [replace(track) for track in self._tracks.pop(str(camera_id), {}).values()]
            return closed
        closed = []
        for camera in list(self._tracks):
            closed.extend(self.close_all(camera))
        return closed

    def active_count(self, camera_id: Optional[str] = None) -> int:
        if camera_id is not None:
            return len(self._tracks.get(str(camera_id), {}))
        return sum(len(tracks) for tracks in self._tracks.values())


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
        self._decode_warned = False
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
            from .ort_runtime import import_onnxruntime

            ort = import_onnxruntime()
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
        if is_nanodet_model(self.config.model, self.model_path):
            size = 416
            resized = cv2.resize(image, (size, size), interpolation=cv2.INTER_LINEAR)
            mean = np.array([103.53, 116.28, 123.675], dtype=np.float32)
            std = np.array([57.375, 57.12, 58.395], dtype=np.float32)
            normalized = (resized.astype(np.float32) - mean) / std
            blob = np.transpose(normalized, (2, 0, 1))
            blob = np.expand_dims(blob, axis=0)
            self._meta = {
                "scale": float(size) / float(max(1, width)),
                "scale_x": float(size) / float(max(1, width)),
                "scale_y": float(size) / float(max(1, height)),
                "pad_x": 0.0,
                "pad_y": 0.0,
                "size": float(size),
                "width": float(width),
                "height": float(height),
            }
            return blob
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
        if self._looks_like_nanodet(outputs):
            return self._decode_nanodet(outputs)
        if is_nanodet_model(self.config.model, self.model_path):
            self._report_decode_mismatch(
                "object model outputs do not match the NanoDet layout "
                "(expected 80-class and 32-regression maps)"
            )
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
    def _looks_like_nanodet(outputs: Any) -> bool:
        try:
            items = list(outputs) if isinstance(outputs, (list, tuple)) else [outputs]
            shapes = [tuple(np.asarray(item).shape) for item in items]
        except Exception:
            return False
        if len(shapes) < 2:
            return False
        # cls score maps end in 80 classes, bbox reg maps end in 32 (reg_max+1=8*4).
        has_cls = any(len(shape) >= 2 and shape[-1] == 80 for shape in shapes)
        has_bbox = any(len(shape) >= 2 and shape[-1] == 32 for shape in shapes)
        return has_cls and has_bbox

    def _decode_nanodet(self, outputs: Any) -> List[ObjectDetection]:
        size = int(self._meta.get("size") or 416)
        width = int(self._meta.get("width") or 0)
        height = int(self._meta.get("height") or 0)
        # Letterbox-free square resize: map model-space pixels back to the
        # original image dimensions.
        scale_x = float(width) / float(size) if size > 0 else 1.0
        scale_y = float(height) / float(size) if size > 0 else 1.0
        reg_max = 7
        project = np.arange(reg_max + 1, dtype=np.float32)
        detections: List[ObjectDetection] = []
        minimum = float(self.config.min_score)
        allowed = {str(label).lower() for label in self.config.objects}
        try:
            items = list(outputs) if isinstance(outputs, (list, tuple)) else [outputs]
        except Exception:
            return []
        cls_maps: Dict[int, np.ndarray] = {}
        bbox_maps: Dict[int, np.ndarray] = {}
        for item in items:
            tensor = np.asarray(item, dtype=np.float32)
            if tensor.ndim == 3:
                if tensor.shape[0] != 1:
                    continue
                tensor = tensor.squeeze(axis=0)
            if tensor.ndim != 2:
                continue
            if tensor.shape[1] == 80:
                cls_maps[int(tensor.shape[0])] = tensor
            elif tensor.shape[1] == 32:
                bbox_maps[int(tensor.shape[0])] = tensor
        # Model outputs may be ordered cls-cls-cls-bbox-bbox-bbox or interleaved;
        # match heads by anchor count instead of trusting the export order.
        matched = False
        for count_anchors in sorted(set(cls_maps) & set(bbox_maps), reverse=True):
            cls_score = cls_maps[count_anchors]
            bbox_pred = bbox_maps[count_anchors]
            feature = int(round(math.sqrt(count_anchors)))
            if feature <= 0 or feature * feature != count_anchors:
                continue
            stride = next(
                (item for item in (8, 16, 32, 64) if size // item == feature),
                None,
            )
            if stride is None:
                continue
            matched = True
            shift_x = np.arange(0, feature) * stride
            shift_y = np.arange(0, feature) * stride
            xv, yv = np.meshgrid(shift_x, shift_y)
            anchors = np.column_stack((xv.flatten(), yv.flatten())).astype(np.float32)
            anchors[:, 0] += 0.5 * (stride - 1)
            anchors[:, 1] += 0.5 * (stride - 1)
            x_exp = np.exp(bbox_pred.reshape(-1, reg_max + 1))
            x_sum = np.sum(x_exp, axis=1, keepdims=True)
            distance = np.dot(x_exp / x_sum, project).reshape(-1, 4) * stride
            x1 = anchors[:, 0] - distance[:, 0]
            y1 = anchors[:, 1] - distance[:, 1]
            x2 = anchors[:, 0] + distance[:, 2]
            y2 = anchors[:, 1] + distance[:, 3]
            class_ids = np.argmax(cls_score, axis=1)
            confidences = np.max(cls_score, axis=1)
            for index in np.nonzero(confidences >= minimum)[0]:
                score = float(confidences[index])
                label_id = int(class_ids[index])
                label = nanodet_label(label_id)
                if allowed and label not in allowed:
                    continue
                rect = _clamp_rect(
                    float(x1[index]) * scale_x,
                    float(y1[index]) * scale_y,
                    float(x2[index]) * scale_x,
                    float(y2[index]) * scale_y,
                    width,
                    height,
                )
                if rect is not None:
                    detections.append(
                        ObjectDetection(label=label, score=score, rect=rect)
                    )
        if not matched:
            self._report_decode_mismatch(
                "object model outputs do not match the NanoDet layout "
                "(expected square anchor grids for strides 8/16/32/64)"
            )
        elif self.status.available:
            self.status.reason = "ready"
        return _nms(detections, float(self.config.nms_iou))[:200]

    def _report_decode_mismatch(self, reason: str) -> None:
        if self.status.available:
            self.status.reason = reason
        if self._decode_warned:
            return
        self._decode_warned = True
        log.warning(
            "object model decode mismatch",
            extra={"event": "objects.decode_mismatch", "detail": reason},
        )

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


def is_nanodet_model(model: str, model_path: Optional[Path] = None) -> bool:
    text = "%s %s" % (model or "", model_path or "")
    return "nanodet" in text.lower()


def nanodet_label(class_id: int) -> str:
    """NanoDet uses zero-based COCO ids (0=person, 1=bicycle, 2=car...)."""
    if int(class_id) == 0:
        return "person"
    return COCO_LABELS.get(int(class_id) + 1, "class_%d" % int(class_id))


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
