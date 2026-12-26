"""First-run setup dialog for the desktop application.

Ordinary users should never need the CLI just to start Vigil. This dialog
creates the administrator, enables the local web UI and recording by default,
and keeps biometric face recognition explicitly opt-in.
"""

from __future__ import annotations

from pathlib import Path
from typing import Optional

from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..config.loader import load_config
from ..first_run import FirstRunResult, complete_first_run_setup
from .theme import build_theme, resource_path

__all__ = ["FirstRunDialog"]


class FirstRunDialog(QDialog):
    def __init__(
        self,
        config_path: Path,
        data_dir: Optional[Path] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.config_path = Path(config_path)
        self.data_dir = Path(data_dir) if data_dir is not None else None
        self.result_data: Optional[FirstRunResult] = None
        self.setWindowTitle("Vigil - First-run setup")
        self.setModal(True)
        self.setMinimumWidth(520)
        try:
            scheme = load_config(self.config_path).app.theme
        except Exception:
            scheme = "dark"
        if scheme not in ("dark", "light"):
            scheme = "dark"
        self.setStyleSheet(build_theme(scheme))

        outer = QVBoxLayout(self)
        outer.setContentsMargins(28, 24, 28, 24)
        outer.setSpacing(16)

        brand_row = QHBoxLayout()
        brand_row.setSpacing(12)
        brand_emblem = QLabel()
        brand_emblem.setObjectName("BrandMark")
        emblem = QPixmap(str(resource_path("vigil_emblem.png")))
        if not emblem.isNull():
            brand_emblem.setPixmap(
                emblem.scaled(44, 44, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            )
        brand_emblem.setAccessibleName("Vigil emblem")
        brand_row.addWidget(brand_emblem)
        brand = QLabel()
        brand.setObjectName("BrandWordmark")
        wordmark = QPixmap(str(resource_path("vigil_wordmark.png")))
        if not wordmark.isNull():
            brand.setPixmap(
                wordmark.scaledToHeight(30, Qt.SmoothTransformation)
            )
        brand.setAccessibleName("Vigil")
        brand_row.addWidget(brand, 0, Qt.AlignVCenter)
        brand_row.addStretch(1)
        outer.addLayout(brand_row)

        heading = QLabel("Welcome to your local NVR")
        heading.setObjectName("DialogHeading")
        outer.addWidget(heading)

        intro = QLabel(
            "Create the administrator account. Nothing is sent to the cloud; "
            "the desktop app and local web UI run on this machine."
        )
        intro.setObjectName("Muted")
        intro.setWordWrap(True)
        outer.addWidget(intro)

        panel = QFrame()
        panel.setObjectName("Panel")
        form = QFormLayout(panel)
        form.setContentsMargins(16, 16, 16, 16)
        form.setHorizontalSpacing(16)
        form.setVerticalSpacing(12)

        self.username_input = QLineEdit("admin")
        self.username_input.setAccessibleName("Admin username")
        self.username_input.setMaxLength(32)
        form.addRow("Admin username", self.username_input)

        self.password_input = QLineEdit()
        self.password_input.setEchoMode(QLineEdit.EchoMode.Password)
        self.password_input.setPlaceholderText("At least 8 characters")
        self.password_input.setAccessibleName("Admin password")
        form.addRow("Password", self.password_input)

        self.confirm_input = QLineEdit()
        self.confirm_input.setEchoMode(QLineEdit.EchoMode.Password)
        self.confirm_input.setAccessibleName("Confirm password")
        form.addRow("Confirm password", self.confirm_input)

        self.show_password = QCheckBox("Show password while typing")
        self.show_password.toggled.connect(self._toggle_echo)
        form.addRow("", self.show_password)
        outer.addWidget(panel)

        options_title = QLabel("Startup options")
        options_title.setObjectName("SectionTitle")
        outer.addWidget(options_title)

        options = QFrame()
        options.setObjectName("Panel")
        options_layout = QVBoxLayout(options)
        options_layout.setContentsMargins(16, 16, 16, 16)
        options_layout.setSpacing(8)

        self.web_checkbox = QCheckBox(
            "Start the local Web UI with Vigil (http://127.0.0.1:8080)"
        )
        self.web_checkbox.setChecked(True)
        self.web_checkbox.setAccessibleName("Enable local web UI")
        options_layout.addWidget(self.web_checkbox)

        self.recording_checkbox = QCheckBox(
            "Enable continuous recording for cameras added later"
        )
        self.recording_checkbox.setChecked(True)
        self.recording_checkbox.setAccessibleName("Enable recording")
        options_layout.addWidget(self.recording_checkbox)

        self.face_checkbox = QCheckBox(
            "Enable biometric face recognition (experimental; model files required)"
        )
        self.face_checkbox.setChecked(False)
        self.face_checkbox.setAccessibleName("Enable face recognition")
        options_layout.addWidget(self.face_checkbox)
        face_note = QLabel(
            "Face recognition is off by default. Turn it on only if you have a "
            "lawful basis, have shown notices, and installed/fetched a face model."
        )
        face_note.setObjectName("Muted")
        face_note.setWordWrap(True)
        options_layout.addWidget(face_note)
        outer.addWidget(options)

        self.error_label = QLabel("")
        self.error_label.setObjectName("Warning")
        self.error_label.setWordWrap(True)
        self.error_label.setVisible(False)
        outer.addWidget(self.error_label)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        self.cancel_button = QPushButton("Quit")
        self.cancel_button.clicked.connect(self.reject)
        self.start_button = QPushButton("Start Vigil")
        self.start_button.setObjectName("Primary")
        self.start_button.setDefault(True)
        self.start_button.clicked.connect(self._submit)
        buttons.addWidget(self.cancel_button)
        buttons.addWidget(self.start_button)
        outer.addLayout(buttons)

        self.password_input.returnPressed.connect(self._submit)
        self.confirm_input.returnPressed.connect(self._submit)

    def _toggle_echo(self, shown: bool) -> None:
        mode = QLineEdit.EchoMode.Normal if shown else QLineEdit.EchoMode.Password
        self.password_input.setEchoMode(mode)
        self.confirm_input.setEchoMode(mode)

    def _show_error(self, message: str) -> None:
        self.error_label.setText(message)
        self.error_label.setVisible(True)

    def _submit(self) -> None:
        username = self.username_input.text().strip()
        password = self.password_input.text()
        confirm = self.confirm_input.text()
        if not username:
            self._show_error("Enter an administrator username.")
            return
        if not password:
            self._show_error("Enter an administrator password.")
            return
        if password != confirm:
            self._show_error("The passwords do not match.")
            return
        try:
            result = complete_first_run_setup(
                self.config_path,
                data_dir=self.data_dir,
                username=username,
                password=password,
                face_opt_in=self.face_checkbox.isChecked(),
                enable_web=self.web_checkbox.isChecked(),
                enable_recording=self.recording_checkbox.isChecked(),
                source="desktop",
            )
        except Exception as err:
            self._show_error(str(err))
            return
        self.result_data = result
        self.accept()
