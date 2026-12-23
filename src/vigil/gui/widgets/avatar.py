"""Square person avatars. No circular masks: the console style is sharp."""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPen, QPixmap

from ..theme import palette


def initials(name: Optional[str]) -> str:
    parts = [part for part in str(name or "").strip().split() if part]
    if not parts:
        return "?"
    if len(parts) == 1:
        return parts[0][:2].upper()
    return (parts[0][0] + parts[-1][0]).upper()


def placeholder_avatar(name: Optional[str], size: int = 64, scheme: str = "dark") -> QPixmap:
    colors = palette(scheme)
    pixmap = QPixmap(int(size), int(size))
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.fillRect(0, 0, size, size, QColor(colors["panel_alt"]))
    painter.setPen(QPen(QColor(colors["muted"]), 1))
    painter.drawRect(0, 0, size - 1, size - 1)
    font = QFont()
    font.setPixelSize(max(11, int(size * 0.32)))
    font.setBold(True)
    painter.setFont(font)
    painter.setPen(QColor(colors["accent"] if name else colors["muted"]))
    painter.drawText(pixmap.rect(), Qt.AlignCenter, initials(name))
    painter.end()
    return pixmap


def avatar_pixmap(
    path: Optional[str],
    name: Optional[str] = None,
    size: int = 64,
    scheme: str = "dark",
) -> QPixmap:
    fallback = placeholder_avatar(name, size=size, scheme=scheme)
    if not path:
        return fallback
    source = QPixmap(str(path))
    if source.isNull():
        return fallback
    colors = palette(scheme)
    size = int(size)
    painter = QPainter(fallback)
    painter.fillRect(0, 0, size, size, QColor(colors["panel"]))
    side = min(source.width(), source.height())
    if side <= 0:
        painter.end()
        return fallback
    left = (source.width() - side) // 2
    top = (source.height() - side) // 2
    cropped = source.copy(left, top, side, side).scaled(
        size, size, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation
    )
    painter.drawPixmap(
        (size - cropped.width()) // 2,
        (size - cropped.height()) // 2,
        cropped,
    )
    painter.setPen(QPen(QColor(colors["muted"]), 1))
    painter.drawRect(0, 0, size - 1, size - 1)
    painter.end()
    return fallback


def avatar_icon(
    path: Optional[str],
    name: Optional[str] = None,
    size: int = 40,
    scheme: str = "dark",
) -> QIcon:
    return QIcon(avatar_pixmap(path, name, size=size, scheme=scheme))
