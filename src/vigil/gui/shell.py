"""Main window: a collapsible rail, six destinations, and no worker calls."""

from __future__ import annotations

from pathlib import Path
from typing import Optional

from PySide6.QtCore import QObject, QSize, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QDesktopServices,
    QGuiApplication,
    QIcon,
    QKeySequence,
    QPainter,
    QPen,
    QPixmap,
    QShortcut,
)
from PySide6.QtCore import QUrl
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QPushButton,
    QSizePolicy,
    QStackedWidget,
    QStatusBar,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from .. import __version__
from ..config.loader import default_config_path
from ..config.models import VigilConfig
from .pages.cameras import CamerasPage
from .pages.diagnostics import DiagnosticsPage
from .pages.events import EventsPage
from .pages.live import LivePage
from .pages.people import PeoplePage
from .pages.settings import SettingsPage
from .theme import build_theme, palette, resource_path
from .tray import TrayIcon

NAV = [
    ("Cameras", "camera"),
    ("Live", "grid"),
    ("Events", "list"),
    ("People", "person"),
    ("Settings", "sliders"),
    ("Diagnostics", "pulse"),
]

RAIL_WIDTH = 76
RAIL_COLLAPSED_WIDTH = 32
RAIL_BUTTON_WIDTH = 56
RAIL_BUTTON_HEIGHT = 56


def _chevron_pixmap(direction: str, color: str, size: int = 16) -> QPixmap:
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing, True)
    pen = QPen(QColor(color))
    pen.setWidthF(2.0)
    painter.setPen(pen)
    middle = size / 2.0
    if direction == "right":
        painter.drawLine(int(middle - 2), int(middle - 5), int(middle + 3), int(middle))
        painter.drawLine(int(middle + 3), int(middle), int(middle - 2), int(middle + 5))
    else:
        painter.drawLine(int(middle + 2), int(middle - 5), int(middle - 3), int(middle))
        painter.drawLine(int(middle - 3), int(middle), int(middle + 2), int(middle + 5))
    painter.end()
    return pixmap


def _chevron_icon(direction: str, scheme: str) -> QIcon:
    colors = palette(scheme)
    icon = QIcon()
    icon.addPixmap(_chevron_pixmap(direction, colors["muted"]), QIcon.Normal, QIcon.Off)
    icon.addPixmap(_chevron_pixmap(direction, colors["text"]), QIcon.Active, QIcon.Off)
    icon.addPixmap(_chevron_pixmap(direction, colors["accent"]), QIcon.Active, QIcon.On)
    return icon


def _nav_pixmap(kind: str, color: str, size: int = 40) -> QPixmap:
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing, True)
    pen = QPen(QColor(color))
    pen.setWidthF(2.0)
    painter.setPen(pen)
    painter.setBrush(Qt.NoBrush)

    if kind == "camera":
        painter.drawRect(10, 14, 20, 14)
        painter.drawRect(16, 18, 8, 6)
        painter.drawLine(16, 10, 24, 10)
    elif kind == "grid":
        painter.drawRect(10, 10, 8, 8)
        painter.drawRect(22, 10, 8, 8)
        painter.drawRect(10, 22, 8, 8)
        painter.drawRect(22, 22, 8, 8)
    elif kind == "list":
        for offset in (12, 20, 28):
            painter.drawLine(17, offset, 30, offset)
            painter.drawPoint(12, offset)
    elif kind == "person":
        painter.drawRect(13, 10, 10, 10)
        painter.drawLine(11, 26, 11, 22)
        painter.drawLine(25, 26, 25, 22)
        painter.drawLine(11, 26, 25, 26)
    elif kind == "sliders":
        for offset in (13, 20, 27):
            painter.drawLine(10, offset, 30, offset)
        painter.setBrush(QColor(color))
        painter.drawRect(13, 10, 6, 6)
        painter.drawRect(21, 17, 6, 6)
        painter.drawRect(14, 24, 6, 6)
    elif kind == "pulse":
        painter.drawLine(10, 20, 15, 20)
        painter.drawLine(15, 20, 18, 13)
        painter.drawLine(18, 13, 22, 27)
        painter.drawLine(22, 27, 25, 20)
        painter.drawLine(25, 20, 30, 20)

    painter.end()
    return pixmap


def _nav_icon(kind: str, scheme: str) -> QIcon:
    colors = palette(scheme)
    icon = QIcon()
    icon.addPixmap(_nav_pixmap(kind, colors["muted"]), QIcon.Normal, QIcon.Off)
    icon.addPixmap(_nav_pixmap(kind, colors["text"]), QIcon.Active, QIcon.Off)
    icon.addPixmap(_nav_pixmap(kind, colors["accent"]), QIcon.Normal, QIcon.On)
    icon.addPixmap(_nav_pixmap(kind, colors["accent"]), QIcon.Active, QIcon.On)
    return icon


class ToastBridge(QObject):
    """Carries notifier messages from the notifier thread onto the GUI thread."""

    message = Signal(str, str)

    def __init__(self, on_message, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self.message.connect(on_message)


class MainWindow(QMainWindow):
    def __init__(
        self,
        context,
        config: VigilConfig,
        config_path: Optional[Path] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.context = context
        self.config = config
        self.config_path = Path(config_path) if config_path else default_config_path()
        self._quitting = False
        self._rail_collapsed = False

        self.setWindowTitle("Vigil - Local NVR")
        self.setWindowIcon(QIcon(str(resource_path("vigil.ico"))))
        self.resize(1320, 840)
        self.setMinimumSize(1024, 680)

        central = QWidget()
        layout = QHBoxLayout(central)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self.rail_panel = QWidget()
        self.rail_panel.setObjectName("Rail")
        self.rail_panel.setFixedWidth(RAIL_WIDTH)
        panel_layout = QVBoxLayout(self.rail_panel)
        panel_layout.setContentsMargins(0, 0, 0, 0)
        panel_layout.setSpacing(0)
        self._panel_layout = panel_layout

        # The toggle owns a fixed-height host pinned to the top-left, so it
        # keeps the exact same window position whether the rail is open or
        # collapsed to its restore strip.
        self._toggle_host = QWidget()
        self._toggle_host.setFixedHeight(36)
        self._toggle_layout = QHBoxLayout(self._toggle_host)
        self._toggle_layout.setContentsMargins(2, 8, 2, 0)
        self._toggle_layout.setSpacing(0)
        self.rail_toggle = QToolButton()
        self.rail_toggle.setObjectName("RailToggle")
        self.rail_toggle.setFixedSize(28, 28)
        self.rail_toggle.setIconSize(QSize(16, 16))
        self.rail_toggle.setToolTip("Hide page panel (Ctrl+B)")
        self.rail_toggle.setAccessibleName("Hide page panel")
        self.rail_toggle.clicked.connect(self.toggle_rail)
        self._toggle_layout.addWidget(self.rail_toggle, 0, Qt.AlignLeft)
        self._toggle_layout.addStretch(1)
        panel_layout.addWidget(self._toggle_host)

        self.rail = QWidget()
        self.rail.setObjectName("RailBody")
        rail_layout = QVBoxLayout(self.rail)
        rail_layout.setContentsMargins(10, 8, 10, 12)
        rail_layout.setSpacing(8)
        panel_layout.addWidget(self.rail, 1)
        panel_layout.addStretch(0)
        self._rail_tail_stretch = panel_layout.count() - 1

        self.rail_shortcut = QShortcut(QKeySequence("Ctrl+B"), self)
        self.rail_shortcut.activated.connect(self.toggle_rail)

        self.stack = QStackedWidget()
        self.cameras_page = CamerasPage(context, self.config_path)
        self.live_page = LivePage(context)
        self.events_page = EventsPage(context)
        self.people_page = PeoplePage(context)
        self.settings_page = SettingsPage(context, self.config_path)
        self.diagnostics_page = DiagnosticsPage(context, self.config_path)
        self.pages = [
            self.cameras_page,
            self.live_page,
            self.events_page,
            self.people_page,
            self.settings_page,
            self.diagnostics_page,
        ]
        for page in self.pages:
            # The shell top bar carries the single Frigate-style page heading;
            # hide the duplicate in-page title while keeping per-page toolbars.
            label = getattr(page, "title_label", None)
            if label is not None:
                label.setVisible(False)
            self.stack.addWidget(page)
            page.feedback_handler = self.show_action_status

        brand = QLabel()
        brand.setObjectName("BrandMark")
        brand.setFixedSize(36, 36)
        brand.setAlignment(Qt.AlignCenter)
        emblem = QPixmap(str(resource_path("vigil_emblem.png")))
        if not emblem.isNull():
            brand.setPixmap(
                emblem.scaled(
                    36,
                    36,
                    Qt.KeepAspectRatio,
                    Qt.SmoothTransformation,
                )
            )
        brand.setToolTip("Vigil - local-first NVR")
        brand.setAccessibleName("Vigil")
        rail_layout.addWidget(brand, 0, Qt.AlignHCenter)

        self.nav_buttons = []
        self.nav_group = QButtonGroup(self)
        self.nav_group.setExclusive(True)
        for index, (label, kind) in enumerate(NAV):
            button = QToolButton()
            button.setObjectName("RailButton")
            button.setText(label)
            button.setToolButtonStyle(Qt.ToolButtonIconOnly)
            button.setIconSize(QSize(24, 24))
            button.setCheckable(True)
            button.setFixedSize(RAIL_BUTTON_WIDTH, RAIL_BUTTON_HEIGHT)
            button.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
            button.setToolTip(label)
            button.setAccessibleName(label)
            button.clicked.connect(
                lambda checked=False, page_index=index: self.set_page(page_index)
            )
            self.nav_buttons.append(button)
            self.nav_group.addButton(button, index)
            rail_layout.addWidget(button, 0, Qt.AlignHCenter)
        rail_layout.addStretch(1)

        self.version_label = QLabel(__version__.rsplit(".", 1)[0])
        self.version_label.setObjectName("Muted")
        self.version_label.setAlignment(Qt.AlignCenter)
        self.version_label.setToolTip("Vigil %s" % __version__)
        rail_layout.addWidget(self.version_label)

        layout.addWidget(self.rail_panel)

        content = QWidget()
        content.setObjectName("ContentArea")
        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(0, 0, 0, 0)
        content_layout.setSpacing(0)

        self.topbar = QWidget()
        self.topbar.setObjectName("TopBar")
        self.topbar.setFixedHeight(60)
        top_layout = QHBoxLayout(self.topbar)
        top_layout.setContentsMargins(24, 0, 24, 0)
        top_layout.setSpacing(12)
        self.page_title_label = QLabel("Live")
        self.page_title_label.setObjectName("TopBarTitle")
        top_layout.addWidget(self.page_title_label)
        self.topbar_subtitle = QLabel("Local NVR - no cloud")
        self.topbar_subtitle.setObjectName("Muted")
        top_layout.addWidget(self.topbar_subtitle)
        top_layout.addStretch(1)
        self.open_web_button = QPushButton("Open Web UI")
        self.open_web_button.setObjectName("TopBarButton")
        self.open_web_button.setToolTip(
            "Open the local browser UI for cameras, zones, models and settings"
        )
        self.open_web_button.setAccessibleName("Open Web UI")
        self.open_web_button.clicked.connect(self.open_web_ui)
        top_layout.addWidget(self.open_web_button)
        content_layout.addWidget(self.topbar)
        content_layout.addWidget(self.stack, 1)
        layout.addWidget(content, 1)
        self.setCentralWidget(central)

        status = QStatusBar()
        self.setStatusBar(status)
        self.backend_label = QLabel("")
        self.backend_label.setObjectName("Muted")
        self.camera_label = QLabel("0 cameras")
        self.camera_label.setObjectName("Muted")
        status.addPermanentWidget(self.camera_label)
        status.addPermanentWidget(self.backend_label)
        self._update_status()

        self.cameras_page.on_applied = self.after_config_applied
        self.settings_page.on_saved = self.apply_config_from_page
        self.diagnostics_page.config_reloaded.connect(self.after_config_reloaded)
        self.scheme = self._resolved_scheme()
        self.apply_scheme(self.config.app.theme)
        self.set_page(1)

        self.tray = TrayIcon(self.show_window, self.quit_app, scheme=self.scheme)
        self.toast_bridge = ToastBridge(self._show_toast, self)
        setter = getattr(self.context, "set_toast_callback", None)
        if callable(setter):
            setter(self.notify)

    # -- navigation ----------------------------------------------------

    def set_page(self, index: int) -> None:
        index = max(0, min(index, len(self.pages) - 1))
        self.stack.setCurrentIndex(index)
        self.nav_buttons[index].setChecked(True)
        self.page_title_label.setText(NAV[index][0])
        if index in (1, 2, 3, 5):
            self.pages[index].refresh()
        if index == 1:
            self.live_page.set_mode("grid")

    def current_page(self):
        return self.pages[self.stack.currentIndex()]

    def web_ui_url(self) -> str:
        raw = getattr(getattr(self.config, "api", None), "enabled", False)
        if not raw:
            return ""
        listen = str(self.config.api.listen or "127.0.0.1:8080").strip()
        if listen.startswith("["):
            host, sep, port = listen[1:].partition("]:")
        else:
            host, sep, port = listen.rpartition(":")
            if not sep:
                host, port = listen, "8080"
        host = host.strip("[]")
        if host in ("", "0.0.0.0", "::", "*"):
            host = "127.0.0.1"
        web = getattr(self.context, "web", None)
        if web is not None and getattr(web, "port", None):
            try:
                host = "127.0.0.1" if web.host in ("0.0.0.0", "::", "") else web.host
                port = int(web.port)
            except Exception:
                pass
        scheme = "https" if self.config.api.tls_cert else "http"
        return "%s://%s:%s" % (scheme, host, port)

    def open_web_ui(self) -> None:
        url = self.web_ui_url()
        if not url:
            self.show_action_status(
                "Local web UI is disabled. Enable it in Settings or rerun setup.",
                "warning",
            )
            return
        QDesktopServices.openUrl(QUrl(url))
        self.show_action_status("Opening web UI at %s" % url, "info")

    def toggle_rail(self) -> None:
        self.set_rail_collapsed(not self._rail_collapsed)

    def set_rail_collapsed(self, collapsed: bool) -> None:
        """Hide the page buttons and shrink the rail to a restore handle."""
        collapsed = bool(collapsed)
        self._rail_collapsed = collapsed
        self.rail.setVisible(not collapsed)
        self.rail_panel.setFixedWidth(
            RAIL_COLLAPSED_WIDTH if collapsed else RAIL_WIDTH
        )
        self._panel_layout.setStretch(self._rail_tail_stretch, 1 if collapsed else 0)
        if collapsed:
            tip = "Show page panel (Ctrl+B)"
        else:
            tip = "Hide page panel (Ctrl+B)"
        self.rail_toggle.setToolTip(tip)
        self.rail_toggle.setAccessibleName("Show page panel" if collapsed else "Hide page panel")
        self.rail_toggle.setIcon(
            _chevron_icon("right" if collapsed else "left", self.scheme)
        )

    def show_rail(self) -> None:
        self.set_rail_collapsed(False)

    def hide_rail(self) -> None:
        self.set_rail_collapsed(True)

    # -- theme ---------------------------------------------------------

    def _resolved_scheme(self) -> str:
        scheme = self.config.app.theme
        if scheme in ("dark", "light"):
            return scheme
        try:
            hints = QGuiApplication.styleHints()
            if hints.colorScheme() == Qt.ColorScheme.Light:
                return "light"
        except Exception:
            pass
        return "dark"

    def apply_theme_from_config(self) -> None:
        self.apply_scheme(self.config.app.theme)
        self._update_status()

    def after_config_applied(self) -> None:
        """Refresh the read-only views after a live config change."""
        self.live_page.refresh()
        self._update_status()

    def apply_config_from_page(self) -> None:
        self.apply_theme_from_config()
        self.after_config_applied()

    def after_config_reloaded(self) -> None:
        """Rebuild editor widgets after the TOML file was reloaded from disk."""
        self.settings_page.reload()
        self.cameras_page.refresh()
        self.apply_config_from_page()

    def apply_scheme(self, scheme: str) -> None:
        self.scheme = scheme if scheme in ("dark", "light") else self._resolved_scheme()
        self.setStyleSheet(build_theme(self.scheme))
        for button, (label, kind) in zip(self.nav_buttons, NAV):
            button.setIcon(_nav_icon(kind, self.scheme))
        self.rail_toggle.setIcon(
            _chevron_icon("right" if self._rail_collapsed else "left", self.scheme)
        )
        self.live_page.set_scheme(self.scheme)
        self.events_page.set_scheme(self.scheme)
        self.people_page.set_scheme(self.scheme)
        if hasattr(self, "tray"):
            self.tray.set_scheme(self.scheme)

    # -- status and notifications --------------------------------------

    def _update_status(self) -> None:
        status = getattr(self.context, "status", None)
        if status is None:
            self.backend_label.setText("Face backend: unknown")
        elif not getattr(status, "available", False):
            self.backend_label.setText("Face backend: motion only")
            self.backend_label.setObjectName("Warning")
        else:
            device = "GPU" if getattr(status, "cuda", False) else "CPU"
            text = "Face backend: %s, %s" % (
                getattr(status, "detector", "none"),
                device,
            )
            reason = getattr(status, "reason", "") or ""
            lowered = reason.lower()
            degraded = any(
                word in lowered
                for word in ("missing", "disabled", "not installed", "not found")
            )
            if degraded:
                text = "%s. %s" % (text, reason)
                self.backend_label.setObjectName("Warning")
            else:
                self.backend_label.setObjectName("Muted")
            self.backend_label.setText(text)
        self.backend_label.style().unpolish(self.backend_label)
        self.backend_label.style().polish(self.backend_label)
        try:
            count = len(self.context.manager.camera_ids)
        except Exception:
            count = 0
        self.camera_label.setText(
            "%d camera%s" % (count, "" if count == 1 else "s")
        )

    def notify(self, title: str, body: str) -> None:
        """Safe to call from any thread; the bridge queues it onto the GUI thread."""
        self.toast_bridge.message.emit(title, body)

    def show_action_status(self, message: str, tone: str = "info") -> None:
        """Mirror a page action in the status bar. GUI thread only."""
        timeout = 6000 if tone == "info" else 12000
        self.statusBar().showMessage(message, timeout)

    def _show_toast(self, title: str, body: str) -> None:
        self.tray.notify(title, body)
        self.statusBar().showMessage("%s: %s" % (title, body), 8000)
        if self.config.notify.sound_enabled:
            QApplication.beep()

    # -- window behaviour ----------------------------------------------

    def show_window(self) -> None:
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def quit_app(self) -> None:
        self._quitting = True
        self.tray.hide()
        QApplication.quit()

    def closeEvent(self, event) -> None:
        if self.tray.available and not self._quitting:
            self.hide()
            event.ignore()
            return
        event.accept()
