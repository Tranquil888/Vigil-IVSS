"""Live video tile. It only reads a LatestFrame and the overlay store."""

from __future__ import annotations

import time
from typing import Optional

import numpy as np
from PySide6.QtCore import QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QSizePolicy, QWidget

from ..theme import palette


class VideoTile(QWidget):
    doubleClicked = Signal()

    def __init__(
        self,
        latest,
        overlays,
        camera_id: str,
        fps: float = 15.0,
        stale_after_s: float = 1.5,
        scheme: str = "dark",
        label: Optional[str] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._latest = latest
        self._overlays = overlays
        self.camera_id = camera_id
        self.label = label or camera_id
        self._stale_after_s = float(stale_after_s)
        self.scheme = scheme
        self.has_signal = False
        self._image: Optional[QImage] = None
        self._frame_ref = None
        self._frame_array = None
        self._source_width = 1
        self._source_height = 1
        self._last_error: Optional[str] = None

        self.setMinimumSize(240, 135)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

        self._timer = QTimer(self)
        self.set_fps(fps)
        self._timer.timeout.connect(self._tick)
        self._timer.start()

    def set_fps(self, fps: float) -> None:
        interval = max(16, int(1000.0 / max(1.0, float(fps))))
        if self._timer.interval() != interval:
            self._timer.setInterval(interval)

    def _tick(self) -> None:
        """Skip hidden tiles, so the inactive grid or single view costs nothing."""
        if not self.isVisible():
            return
        self.refresh()

    def set_scheme(self, scheme: str) -> None:
        self.scheme = scheme
        self.update()

    def stop(self) -> None:
        self._timer.stop()

    def status_text(self) -> str:
        if not self.has_signal:
            return "No signal"
        return "Live"

    def refresh(self, now: Optional[float] = None) -> bool:
        now = time.monotonic() if now is None else float(now)
        try:
            frame = self._latest.latest() if self._latest is not None else None
        except Exception as err:
            frame = None
            self._last_error = str(err)
        if frame is None or frame.image is None:
            self.has_signal = False
            self._frame_ref = None
            self._frame_array = None
            self._image = None
        else:
            age = now - float(frame.captured_at)
            if frame is not self._frame_ref or self._frame_array is None:
                array = np.ascontiguousarray(frame.image)
                self._frame_ref = frame
                self._frame_array = array
                self._image = self._to_qimage_view(array)
                if self._image is not None:
                    self._source_width = max(1, self._image.width())
                    self._source_height = max(1, self._image.height())
            if age > self._stale_after_s:
                self.has_signal = False
            else:
                self.has_signal = self._image is not None
        self.update()
        return self.has_signal

    def sizeHint(self) -> QSize:
        return QSize(480, 270)

    def mouseDoubleClickEvent(self, event) -> None:
        self.doubleClicked.emit()
        super().mouseDoubleClickEvent(event)

    @staticmethod
    def _to_qimage_view(array: np.ndarray) -> Optional[QImage]:
        height, width = array.shape[:2]
        if array.ndim == 2:
            return QImage(
                array.data, width, height, int(array.strides[0]), QImage.Format_Grayscale8
            )
        if array.shape[2] == 3:
            return QImage(
                array.data, width, height, int(array.strides[0]), QImage.Format_BGR888
            )
        if array.shape[2] == 4:
            return QImage(
                array.data, width, height, int(array.strides[0]), QImage.Format_ARGB32
            )
        return None

    @staticmethod
    def _to_qimage(image: np.ndarray) -> Optional[QImage]:
        view = VideoTile._to_qimage_view(np.ascontiguousarray(image))
        return view.copy() if view is not None else None

    def _target(self, width: int, height: int) -> QRect:
        area = self.rect().adjusted(1, 1, -1, -1)
        if width <= 0 or height <= 0 or area.width() <= 0 or area.height() <= 0:
            return QRect()
        scale = min(area.width() / float(width), area.height() / float(height))
        draw_width = max(1, int(width * scale))
        draw_height = max(1, int(height * scale))
        left = area.x() + (area.width() - draw_width) // 2
        top = area.y() + (area.height() - draw_height) // 2
        return QRect(left, top, draw_width, draw_height)

    def paintEvent(self, event) -> None:
        colors = palette(self.scheme)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        outer = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        clip = QPainterPath()
        clip.addRoundedRect(outer, 12.0, 12.0)
        painter.fillPath(clip, QColor(colors["bg"]))
        painter.save()
        painter.setClipPath(clip)

        if not self.has_signal or self._image is None:
            painter.setPen(QPen(QColor(colors["muted"]), 1))
            painter.drawRect(self.rect().adjusted(0, 0, -1, -1))
            painter.setPen(QColor(colors["muted"]))
            painter.drawText(self.rect(), Qt.AlignCenter, "No signal")
            self._paint_camera_tag(painter, self.rect(), colors)
            self._paint_status_tag(painter, self.rect(), colors, False)
            painter.restore()
            painter.end()
            return

        target = self._target(self._image.width(), self._image.height())
        painter.fillRect(target, QColor(colors["panel"]))
        painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
        painter.drawImage(target, self._image)
        self._paint_overlays(painter, target, colors)
        self._paint_camera_tag(painter, target, colors)
        self._paint_status_tag(painter, target, colors, True)
        painter.restore()
        painter.setPen(QPen(QColor(colors["muted"]), 1))
        painter.drawRoundedRect(outer, 12.0, 12.0)
        painter.end()

    def _paint_camera_tag(self, painter: QPainter, area: QRect, colors) -> None:
        label = self.label
        metrics = painter.fontMetrics()
        width = metrics.horizontalAdvance(label) + 16
        box = QRectF(area.left() + 10, area.top() + 10, width, 24)
        background = QColor(colors["panel"])
        background.setAlpha(210)
        painter.setPen(Qt.NoPen)
        painter.setBrush(background)
        painter.drawRoundedRect(box, 8.0, 8.0)
        painter.setPen(QColor(colors["text"]))
        painter.drawText(box.adjusted(8, 0, -4, 0), Qt.AlignVCenter, label)

    def _paint_status_tag(
        self, painter: QPainter, area: QRect, colors, live: bool
    ) -> None:
        text = "LIVE" if live else "NO SIGNAL"
        metrics = painter.fontMetrics()
        width = metrics.horizontalAdvance(text) + 26
        if width > area.width() - 12:
            return
        box = QRectF(area.right() - 10 - width, area.top() + 10, width, 24)
        background = QColor(colors["panel"])
        background.setAlpha(210)
        painter.setPen(Qt.NoPen)
        painter.setBrush(background)
        painter.drawRoundedRect(box, 12.0, 12.0)
        indicator = QRectF(box.left() + 8, box.center().y() - 3, 6, 6)
        painter.setBrush(QColor(colors["accent"] if live else colors["muted"]))
        painter.drawEllipse(indicator)
        painter.setPen(QColor(colors["accent"] if live else colors["muted"]))
        painter.drawText(box.adjusted(18, 0, -4, 0), Qt.AlignVCenter, text)

    def _paint_overlays(self, painter: QPainter, target: QRect, colors) -> None:
        if self._overlays is None:
            return
        items = self._overlays.get(self.camera_id)
        if not items:
            return
        scale_x = target.width() / float(self._source_width)
        scale_y = target.height() / float(self._source_height)
        for item in items:
            x, y, width, height = item.rect
            box = QRect(
                target.left() + int(x * scale_x),
                target.top() + int(y * scale_y),
                max(1, int(width * scale_x)),
                max(1, int(height * scale_y)),
            )
            if item.kind == "known":
                color = QColor(colors["accent"])
            elif item.kind == "unknown":
                color = QColor(colors["danger"])
            else:
                color = QColor(colors["warn"])
            painter.setPen(QPen(color, 2))
            painter.drawRect(box)
            metrics = painter.fontMetrics()
            label_width = metrics.horizontalAdvance(item.label) + 8
            tag = QRect(box.left(), max(target.top(), box.top() - 18), label_width, 18)
            painter.fillRect(tag, color)
            painter.setPen(QColor(colors["on_accent"]))
            painter.drawText(tag.adjusted(4, 0, 0, 0), Qt.AlignVCenter, item.label)
