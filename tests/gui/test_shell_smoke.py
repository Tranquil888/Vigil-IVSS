import threading
from types import SimpleNamespace

from tests.gui.fakes import FakeContext
from vigil.config.models import CameraConfig, VigilConfig
from vigil.gui.shell import (
    NAV,
    RAIL_BUTTON_HEIGHT,
    RAIL_BUTTON_WIDTH,
    RAIL_COLLAPSED_WIDTH,
    RAIL_WIDTH,
    MainWindow,
)


def build_window(tmp_path):
    config = VigilConfig(
        cameras=[CameraConfig(id="front", name="Front door", source="0")]
    )
    context = FakeContext(config)
    window = MainWindow(context, config, config_path=tmp_path / "config.toml")
    return window, context


def test_window_uses_the_brand_emblem(qapp, tmp_path):
    from PySide6.QtCore import QPoint
    from PySide6.QtWidgets import QLabel

    window, _context = build_window(tmp_path)
    try:
        assert not window.windowIcon().isNull()
        brand = window.findChild(QLabel, "BrandMark")
        assert brand is not None
        assert brand.pixmap() is not None and not brand.pixmap().isNull()
        window.show()
        qapp.processEvents()
        toggle_bottom = window._toggle_host.mapTo(window, QPoint(0, 0)).y() + window._toggle_host.height()
        brand_top = brand.mapTo(window, QPoint(0, 0)).y()
        assert brand_top >= toggle_bottom + 8
    finally:
        window._quitting = True
        window.close()


def test_window_has_the_expected_destinations(qapp, tmp_path):
    window, _context = build_window(tmp_path)
    assert len(NAV) == 6
    assert len(window.nav_buttons) == 6
    assert len(window.pages) == 6
    assert [button.text() for button in window.nav_buttons] == [
        "Cameras",
        "Live",
        "Events",
        "People",
        "Settings",
        "Diagnostics",
    ]
    window._quitting = True
    window.close()


def test_diagnostics_page_reports_paths_and_backend(qapp, tmp_path):
    window, _context = build_window(tmp_path)

    text = window.diagnostics_page.report()

    assert "Vigil diagnostics" in text
    assert "models" in text.lower()
    assert "Backend" in text
    window._quitting = True
    window.close()


def test_each_navigation_button_switches_the_stack(qapp, tmp_path):
    window, _context = build_window(tmp_path)
    for index, button in enumerate(window.nav_buttons):
        button.click()
        assert window.stack.currentIndex() == index
        assert window.current_page() is window.pages[index]
    window._quitting = True
    window.close()


def test_window_starts_on_live(qapp, tmp_path):
    window, _context = build_window(tmp_path)
    assert window.stack.currentIndex() == 1
    assert window.nav_buttons[1].isChecked()
    window._quitting = True
    window.close()


def test_theme_switch_updates_the_stylesheet(qapp, tmp_path):
    window, _context = build_window(tmp_path)
    window.apply_scheme("light")
    assert window.scheme == "light"
    assert "#EFEFEF" in window.styleSheet()
    window.apply_scheme("dark")
    assert "#0B0B0B" in window.styleSheet()
    window._quitting = True
    window.close()


def test_notification_reaches_the_status_bar(qapp, tmp_path):
    window, _context = build_window(tmp_path)
    window.notify("Vigil: Ann", "Ann was recognised at Front door.")
    assert "Ann was recognised" in window.statusBar().currentMessage()
    window._quitting = True
    window.close()


def test_notification_from_a_worker_thread_is_queued(qapp, tmp_path):
    window, _context = build_window(tmp_path)

    worker = threading.Thread(
        target=window.notify, args=("Vigil: Ann", "Ann was recognised.")
    )
    worker.start()
    worker.join()
    qapp.processEvents()

    assert "Ann was recognised" in window.statusBar().currentMessage()
    window._quitting = True
    window.close()


def test_status_bar_warns_when_recognition_is_disabled(qapp, tmp_path):
    window, context = build_window(tmp_path)
    context.status = SimpleNamespace(
        available=True,
        cuda=False,
        detector="dlib_cnn",
        reason=(
            "recognition is disabled, missing "
            "shape_predictor_68_face_landmarks.dat"
        ),
    )

    window._update_status()

    assert "recognition is disabled" in window.backend_label.text()
    assert window.backend_label.objectName() == "Warning"
    window._quitting = True
    window.close()


def test_every_navigation_button_has_the_same_fixed_size(qapp, tmp_path):
    window, _context = build_window(tmp_path)
    window.show()
    qapp.processEvents()

    sizes = {(button.width(), button.height()) for button in window.nav_buttons}
    assert sizes == {(RAIL_BUTTON_WIDTH, RAIL_BUTTON_HEIGHT)}
    assert all(
        button.minimumSize() == button.maximumSize() for button in window.nav_buttons
    )
    window._quitting = True
    window.close()


def test_page_panel_can_be_hidden_and_restored(qapp, tmp_path):
    from PySide6.QtCore import QPoint

    window, _context = build_window(tmp_path)
    window.show()
    qapp.processEvents()
    assert window.rail_panel.width() == RAIL_WIDTH
    assert not window.rail.isHidden()
    start_position = window.rail_toggle.mapTo(window, QPoint(0, 0))
    start_size = window.rail_toggle.size()

    window.rail_toggle.click()
    qapp.processEvents()

    assert window._rail_collapsed is True
    assert window.rail.isHidden()
    assert window.rail_panel.width() == RAIL_COLLAPSED_WIDTH
    assert "Show page panel" in window.rail_toggle.toolTip()
    assert window.rail_toggle.mapTo(window, QPoint(0, 0)) == start_position
    assert window.rail_toggle.size() == start_size

    window.rail_toggle.click()
    qapp.processEvents()

    assert window._rail_collapsed is False
    assert not window.rail.isHidden()
    assert window.rail_panel.width() == RAIL_WIDTH
    assert window.rail_toggle.mapTo(window, QPoint(0, 0)) == start_position
    assert window.rail_toggle.size() == start_size
    window._quitting = True
    window.close()


def test_shell_shows_the_major_minor_version(qapp, tmp_path):
    window, _context = build_window(tmp_path)
    try:
        from vigil import __version__

        assert window.version_label.text() == __version__.rsplit(".", 1)[0]
    finally:
        window._quitting = True
        window.close()


def test_open_web_ui_uses_configured_loopback_url(qapp, tmp_path, monkeypatch):
    from vigil.gui import shell as shell_module

    config = VigilConfig(
        api={"enabled": True, "listen": "127.0.0.1:18099"},
        cameras=[CameraConfig(id="front", name="Front door", source="0")],
    )
    context = FakeContext(config)
    window = MainWindow(context, config, config_path=tmp_path / "config.toml")
    opened = []
    try:
        monkeypatch.setattr(
            shell_module.QDesktopServices,
            "openUrl",
            lambda url: opened.append(url.toString()) or True,
        )
        assert window.page_title_label.text() == "Live"
        assert window.open_web_button.isEnabled()
        window.open_web_button.click()
        assert opened == ["http://127.0.0.1:18099"]
    finally:
        window._quitting = True
        window.close()


def test_open_web_ui_reports_disabled_server(qapp, tmp_path, monkeypatch):
    from vigil.gui import shell as shell_module

    window, _context = build_window(tmp_path)
    opened = []
    try:
        monkeypatch.setattr(
            shell_module.QDesktopServices,
            "openUrl",
            lambda url: opened.append(url.toString()) or True,
        )
        window.open_web_ui()
        assert opened == []
        assert "disabled" in window.statusBar().currentMessage().lower()
    finally:
        window._quitting = True
        window.close()
