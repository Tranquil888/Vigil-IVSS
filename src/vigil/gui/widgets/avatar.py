"""Square person avatars. No circular masks: the console style is sharp."""

from __future__ import annotations

import os
from typing import Dict, Optional, Tuple

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPen, QPixmap

from ..theme import palette

_AVATAR_CACHE: Dict[Tuple, QPixmap] = {}
_AVATAR_CACHE_LIMIT = 512


def _file_stamp(path: Optional[str]) -> int:
    if not path:
        return -1
    try:
        return int(os.stat(str(path)).st_mtime_ns)
    except OSError:
        return -1


def _cache_put(key: Tuple, pixmap: QPixmap) -> QPixmap:
    if len(_AVATAR_CACHE) >= _AVATAR_CACHE_LIMIT:
        _AVATAR_CACHE.pop(next(iter(_AVATAR_CACHE)))
    _AVATAR_CACHE[key] = pixmap
    return pixmap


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
    key = (
        str(path or ""),
        _file_stamp(path),
        str(name or ""),
        int(size),
        str(scheme),
    )
    cached = _AVATAR_CACHE.get(key)
    if cached is not None:
        return cached
    fallback = placeholder_avatar(name, size=size, scheme=scheme)
    if not path:
        return _cache_put(key, fallback)
    source = QPixmap(str(path))
    if source.isNull():
        return _cache_put(key, fallback)
    colors = palette(scheme)
    size = int(size)
    painter = QPainter(fallback)
    painter.fillRect(0, 0, size, size, QColor(colors["panel"]))
    side = min(source.width(), source.height())
    if side <= 0:
        painter.end()
        return _cache_put(key, fallback)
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
    return _cache_put(key, fallback)


def avatar_icon(
    path: Optional[str],
    name: Optional[str] = None,
    size: int = 40,
    scheme: str = "dark",
) -> QIcon:
    return QIcon(avatar_pixmap(path, name, size=size, scheme=scheme))
