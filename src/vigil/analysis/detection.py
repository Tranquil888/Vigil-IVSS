"""Robust still-photo face detection for enrollment and gallery rebuilds.

The live pipeline keeps a single cheap detector call because it runs per
sampled frame. Imported photos are different: they can be tiny crops, large
group shots, or low-contrast phone images, and refusing an import just because
the first pass missed a small face is wrong. This helper retries with HOG,
upscaling, contrast enhancement, and overlapping tiles, mapping every result
back to the original image coordinates.
"""

from __future__ import annotations

import logging
from typing import Iterable, List, Optional, Sequence, Tuple

import cv2
import numpy as np

Rect = Tuple[int, int, int, int]

log = logging.getLogger(__name__)


def _bbox_area(rect: Rect) -> int:
    return max(0, int(rect[2])) * max(0, int(rect[3]))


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
    union = _bbox_area(first) + _bbox_area(second) - overlap
    return overlap / float(union) if union > 0 else 0.0


def _clamp(rect: Sequence[float], width: int, height: int) -> Optional[Rect]:
    x, y, w, h = [int(round(float(value))) for value in rect]
    x = max(0, min(x, width))
    y = max(0, min(y, height))
    right = max(0, min(x + max(1, w), width))
    bottom = max(0, min(y + max(1, h), height))
    if right - x < 2 or bottom - y < 2:
        return None
    return (x, y, right - x, bottom - y)


def _dedupe(rects: Iterable[Rect], iou_limit: float = 0.35) -> List[Rect]:
    ordered = sorted(rects, key=_bbox_area, reverse=True)
    kept: List[Rect] = []
    for rect in ordered:
        if any(_iou(rect, other) >= iou_limit for other in kept):
            continue
        kept.append(rect)
    return kept


def _detect_safe(backend, image: np.ndarray) -> List[Rect]:
    try:
        result = backend.detect(image)
    except Exception:
        log.exception("still-photo face detection failed")
        return []
    rects: List[Rect] = []
    for item in result or []:
        clamped = _clamp(item, image.shape[1], image.shape[0])
        if clamped is not None:
            rects.append(clamped)
    return rects


def _detect_hog_safe(backend, image: np.ndarray, upsample: int = 0) -> List[Rect]:
    detect_hog = getattr(backend, "detect_hog", None)
    if not callable(detect_hog):
        return []
    try:
        result = detect_hog(image, upsample=upsample)
    except Exception:
        log.exception("still-photo HOG fallback failed")
        return []
    rects: List[Rect] = []
    for item in result or []:
        clamped = _clamp(item, image.shape[1], image.shape[0])
        if clamped is not None:
            rects.append(clamped)
    return rects


def _enhance(image: np.ndarray) -> np.ndarray:
    """Local contrast enhancement, useful for backlit or washed-out photos."""
    if image.ndim == 2:
        clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
        return clahe.apply(image)
    try:
        lab = cv2.cvtColor(image, cv2.COLOR_BGR2LAB)
        lightness, first, second = cv2.split(lab)
        clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
        merged = cv2.merge((clahe.apply(lightness), first, second))
        return cv2.cvtColor(merged, cv2.COLOR_LAB2BGR)
    except Exception:
        return image


def _upscaled(image: np.ndarray, factor: float) -> np.ndarray:
    return cv2.resize(
        image,
        None,
        fx=float(factor),
        fy=float(factor),
        interpolation=cv2.INTER_CUBIC,
    )


def _detect_tiles(
    backend,
    image: np.ndarray,
    grid: int,
    overlap: float = 0.18,
) -> List[Rect]:
    height, width = image.shape[:2]
    rects: List[Rect] = []
    step_x = width / float(grid)
    step_y = height / float(grid)
    pad_x = int(step_x * overlap)
    pad_y = int(step_y * overlap)
    for row in range(grid):
        for column in range(grid):
            left = max(0, int(column * step_x) - pad_x)
            top = max(0, int(row * step_y) - pad_y)
            right = min(width, int((column + 1) * step_x) + pad_x)
            bottom = min(height, int((row + 1) * step_y) + pad_y)
            if right - left < 16 or bottom - top < 16:
                continue
            tile = image[top:bottom, left:right]
            found = _detect_safe(backend, tile)
            if not found:
                found = _detect_hog_safe(backend, _enhance(tile), upsample=1)
            for x, y, w, h in found:
                mapped = _clamp((x + left, y + top, w, h), width, height)
                if mapped is not None:
                    rects.append(mapped)
    return _dedupe(rects)


def detect_faces(backend, image: Optional[np.ndarray]) -> List[Rect]:
    """Return face rectangles in original image coordinates.

    The fast configured-detector pass runs first. Only a miss triggers the
    more expensive fallbacks, so clear portraits stay cheap and hard photos
    still import.
    """
    if backend is None or image is None or getattr(image, "size", 0) == 0:
        return []
    height, width = image.shape[:2]
    if width < 2 or height < 2:
        return []
    longest = max(width, height)

    found = _detect_safe(backend, image)
    if found:
        return _dedupe(found)

    # HOG at native resolution and with one upsampling pass. This rescues
    # small crops where the CNN detector wants more pixels than exist.
    for upsample in (0, 1):
        found = _detect_hog_safe(backend, image, upsample=upsample)
        if found:
            return _dedupe(found)

    # Small images: upscale before retrying, both configured and HOG.
    if longest <= 1000:
        for factor in (2.0, 3.0):
            scaled = _upscaled(image, factor)
            found = _detect_safe(backend, scaled)
            if not found:
                found = _detect_hog_safe(backend, scaled, upsample=0)
            if found:
                return _dedupe(
                    [
                        rect
                        for x, y, w, h in found
                        if (
                            rect := _clamp(
                                (x / factor, y / factor, w / factor, h / factor),
                                width,
                                height,
                            )
                        )
                        is not None
                    ]
                )

    # Large images: the backend downscales to max_detect_side, which can
    # shrink distant faces below the detector's minimum. Scan overlapping
    # tiles at native detail instead.
    if longest >= 480:
        found = _detect_tiles(
            backend, image, 2 if longest <= 2400 else 3
        )
        if found:
            return found

    # Last resort: contrast-enhanced frames at native size and upscaled.
    enhanced = _enhance(image)
    found = _detect_safe(backend, enhanced)
    if not found:
        found = _detect_hog_safe(backend, enhanced, upsample=1)
    if found:
        return _dedupe(found)
    if longest <= 1000:
        scaled = _upscaled(enhanced, 2.0)
        found = _detect_safe(backend, scaled) or _detect_hog_safe(
            backend, scaled, upsample=1
        )
        if found:
            return _dedupe(
                [
                    rect
                    for x, y, w, h in found
                    if (
                        rect := _clamp(
                            (x / 2.0, y / 2.0, w / 2.0, h / 2.0), width, height
                        )
                    )
                    is not None
                ]
            )
    return []


def crop_face(image: np.ndarray, rect: Rect, size: int = 192, margin: float = 0.35) -> Optional[np.ndarray]:
    """Square face crop with a little context, used for person avatars."""
    if image is None or image.size == 0:
        return None
    height, width = image.shape[:2]
    x, y, w, h = [int(value) for value in rect]
    side = int(max(w, h) * (1.0 + margin * 2.0))
    side = max(16, side)
    center_x = x + w / 2.0
    center_y = y + h / 2.0
    left = int(round(center_x - side / 2.0))
    top = int(round(center_y - side / 2.0))
    # Keep the crop inside the frame by shifting before clamping.
    if left < 0:
        left = 0
    if top < 0:
        top = 0
    if left + side > width:
        left = max(0, width - side)
    if top + side > height:
        top = max(0, height - side)
    right = min(width, left + side)
    bottom = min(height, top + side)
    if right - left < 2 or bottom - top < 2:
        return None
    crop = image[top:bottom, left:right]
    if crop.ndim == 2:
        crop = cv2.cvtColor(crop, cv2.COLOR_GRAY2BGR)
    interpolation = cv2.INTER_AREA if max(crop.shape[:2]) > size else cv2.INTER_CUBIC
    return cv2.resize(crop, (int(size), int(size)), interpolation=interpolation)
