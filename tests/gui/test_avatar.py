import os

from PySide6.QtGui import QColor, QPixmap

from vigil.gui.widgets.avatar import avatar_pixmap


def _write(path, color):
    pixmap = QPixmap(32, 32)
    pixmap.fill(QColor(color))
    assert pixmap.save(str(path))
    return path


def test_avatar_pixmap_is_cached_and_invalidates_when_the_file_changes(qapp, tmp_path):
    path = _write(tmp_path / "avatar.png", "#34D058")
    first = avatar_pixmap(str(path), "Ann", size=40, scheme="dark")
    second = avatar_pixmap(str(path), "Ann", size=40, scheme="dark")
    assert first is second

    _write(path, "#B42318")
    stamp = os.stat(str(path)).st_mtime_ns
    os.utime(str(path), ns=(stamp + 1_000_000, stamp + 1_000_000))

    third = avatar_pixmap(str(path), "Ann", size=40, scheme="dark")
    assert third is not first


def test_placeholder_avatar_is_cached_by_name_size_and_scheme(qapp):
    first = avatar_pixmap(None, "Ann", size=40, scheme="dark")
    second = avatar_pixmap(None, "Ann", size=40, scheme="dark")
    other = avatar_pixmap(None, "Bob", size=40, scheme="dark")
    assert first is second
    assert other is not first
