"""Optional passive liveness/spoof check. Disabled by default.

No liveness model weights are bundled. The adapter accepts a local ONNX
model whose output is a single live/spoof score; a missing model leaves the
checker unavailable rather than claiming faces are verified.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, List, Optional, Tuple

import cv2
import numpy as np

from ..config.models import LivenessConfig


@dataclass
class LivenessResult:
    available: bool
    live: Optional[bool]
    score: Optional[float]
    reason: str


class LivenessChecker:
    def __init__(
        self,
        config: Optional[LivenessConfig] = None,
        model_path: Optional[Path] = None,
        *,
        session_factory: Optional[Callable[[str], Any]] = None,
    ) -> None:
        self.config = config or LivenessConfig()
        self.model_path = (
            Path(model_path)
            if model_path is not None
            else (Path(self.config.model_path).expanduser() if self.config.model_path else None)
        )
        self._session = None
        self._input_name = "input"
        self.available = False
        self.reason = "liveness is disabled"
        if not self.config.enabled:
            return
        if self.model_path is None or not self.model_path.is_file():
            self.reason = "liveness model file is missing"
            return
        try:
            if session_factory is not None:
                self._session = session_factory(str(self.model_path))
            else:
                from .ort_runtime import import_onnxruntime

                ort = import_onnxruntime()
                self._session = ort.InferenceSession(
                    str(self.model_path),
                    providers=ort.get_available_providers(),
                )
            try:
                inputs = self._session.get_inputs()
                if inputs:
                    self._input_name = getattr(inputs[0], "name", "input") or "input"
            except Exception:
                pass
            self.available = True
            self.reason = "ready"
        except Exception as err:
            self.reason = "liveness runtime is unavailable: %s" % err

    @property
    def status(self) -> dict:
        return {
            "enabled": bool(self.config.enabled),
            "available": bool(self.available),
            "validated": False,
            "model": self.config.model,
            "reason": self.reason,
            "caveat": (
                "No anti-spoofing/liveness model has been validated; "
                "optical spoofing is possible and the optional hook is not a security guarantee."
            ),
        }

    def _preprocess(self, crop: np.ndarray) -> np.ndarray:
        resized = cv2.resize(crop, (80, 80), interpolation=cv2.INTER_AREA)
        rgb = cv2.cvtColor(resized, cv2.COLOR_BGR2RGB).astype(np.float32) / 255.0
        return np.expand_dims(np.transpose(rgb, (2, 0, 1)), axis=0)

    def check(self, image: np.ndarray, rect: Tuple[int, int, int, int]) -> LivenessResult:
        if not self.config.enabled:
            return LivenessResult(False, None, None, "liveness is disabled")
        if not self.available or self._session is None:
            return LivenessResult(False, None, None, self.reason)
        try:
            x, y, w, h = [int(value) for value in rect]
            height, width = image.shape[:2]
            left = max(0, min(width - 1, x))
            top = max(0, min(height - 1, y))
            right = max(left + 1, min(width, x + w))
            bottom = max(top + 1, min(height, y + h))
            crop = image[top:bottom, left:right]
            if crop.size == 0:
                return LivenessResult(True, None, None, "empty face crop")
            blob = self._preprocess(crop)
            outputs = self._session.run(None, {self._input_name: blob})
            array = np.asarray(outputs[0] if isinstance(outputs, (list, tuple)) else outputs, dtype=np.float32)
            score = float(array.reshape(-1)[0])
            if score > 1.0 or score < 0.0:
                # Some models return logits; squash into 0..1.
                score = float(1.0 / (1.0 + np.exp(-max(-60.0, min(60.0, score)))))
            live = score >= float(self.config.threshold)
            return LivenessResult(
                True,
                live,
                score,
                "ok" if live else "spoof_suspected",
            )
        except Exception as err:
            return LivenessResult(True, None, None, "liveness check failed: %s" % err)
