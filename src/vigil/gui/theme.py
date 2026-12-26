"""Theme tokens and the single QSS builder for both schemes.

The palette follows docs/DESIGN.md: one neutral graphite ramp, off-white
primary buttons, one muted green signal accent for active/selected states and
red reserved for alerts. The desktop layout follows the Frigate-style shell: a
slim icon rail, a top bar with an Open Web UI action, and rounded cards with
one-pixel divider lines.
"""

from __future__ import annotations

from pathlib import Path
from typing import Dict, List, Tuple

DARK = {
    "bg": "#0B0B0B",
    "panel": "#141414",
    "panel_alt": "#1D1D1D",
    "panel_hover": "#252525",
    "line": "#383838",
    "field": "#0E0E0E",
    "text": "#F0F0F0",
    "muted": "#A8A8A8",
    "accent": "#7CC79A",
    "accent_fill": "#7CC79A",
    "on_accent": "#0B0B0B",
    "primary_fill": "#ECECEC",
    "primary_fill_hover": "#FFFFFF",
    "primary_fill_pressed": "#CFCFCF",
    "on_primary": "#111111",
    "warn": "#DC8383",
    "danger": "#DC8383",
}

LIGHT = {
    "bg": "#EFEFEF",
    "panel": "#FFFFFF",
    "panel_alt": "#E7E7E7",
    "panel_hover": "#DBDBDB",
    "line": "#C4C4C4",
    "field": "#FFFFFF",
    "text": "#141414",
    "muted": "#555555",
    "accent": "#1D6B3C",
    "accent_fill": "#1D6B3C",
    "on_accent": "#FFFFFF",
    "primary_fill": "#1B1B1B",
    "primary_fill_hover": "#2E2E2E",
    "primary_fill_pressed": "#0B0B0B",
    "on_primary": "#FAFAFA",
    "warn": "#B42318",
    "danger": "#B42318",
}

PALETTES: Dict[str, Dict[str, str]] = {"dark": DARK, "light": LIGHT}

# Foreground and background token pairs that carry text or a control label.
TEXT_PAIRS: List[Tuple[str, str]] = [
    ("text", "bg"),
    ("text", "panel"),
    ("text", "panel_alt"),
    ("text", "panel_hover"),
    ("muted", "bg"),
    ("muted", "panel"),
    ("muted", "panel_alt"),
    ("accent", "bg"),
    ("accent", "panel"),
    ("warn", "bg"),
    ("warn", "panel"),
    ("danger", "bg"),
    ("danger", "panel"),
    ("on_accent", "accent_fill"),
    ("on_primary", "primary_fill"),
    ("on_primary", "primary_fill_hover"),
    ("on_primary", "primary_fill_pressed"),
]


def resource_path(name: str) -> Path:
    """Return a path to a packaged GUI resource."""
    return Path(__file__).with_name("resources") / name


def _channel(value: str) -> float:
    value = value / 255.0
    if value <= 0.03928:
        return value / 12.92
    return ((value + 0.055) / 1.055) ** 2.4


def relative_luminance(hex_color: str) -> float:
    text = hex_color.lstrip("#")
    red = _channel(int(text[0:2], 16))
    green = _channel(int(text[2:4], 16))
    blue = _channel(int(text[4:6], 16))
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue


def contrast_ratio(foreground: str, background: str) -> float:
    first = relative_luminance(foreground)
    second = relative_luminance(background)
    lighter, darker = max(first, second), min(first, second)
    return (lighter + 0.05) / (darker + 0.05)


def palette(scheme: str) -> Dict[str, str]:
    try:
        return PALETTES[scheme]
    except KeyError:
        raise ValueError("unknown theme scheme %r" % scheme)


def build_theme(scheme: str = "dark") -> str:
    colors = dict(palette(scheme))
    check_icon = resource_path("check-%s.png" % scheme)
    colors["check"] = check_icon.as_posix()
    base = """
* {{
    font-family: "Segoe UI Variable", "Segoe UI", sans-serif;
    font-size: 12px;
    color: {text};
}}
QWidget {{
    background: {bg};
}}
QMainWindow, QDialog {{
    background: {bg};
}}
QWidget#ContentArea {{
    background: {bg};
}}
QWidget#TopBar {{
    background: {panel};
    border-bottom: 1px solid {line};
}}
QLabel#TopBarTitle {{
    font-size: 20px;
    font-weight: 600;
    color: {text};
}}
QPushButton#TopBarButton {{
    background: {panel_alt};
    border: 1px solid {line};
    border-radius: 8px;
    padding: 8px 12px;
    color: {text};
    font-weight: 500;
}}
QPushButton#TopBarButton:hover {{
    background: {panel_hover};
    border-color: {muted};
}}
QPushButton#TopBarButton:pressed {{
    background: {line};
    border-color: {muted};
}}
QPushButton#TopBarButton:focus {{
    border-color: {text};
}}
QLabel#BrandMark {{
    background: transparent;
    border: none;
}}
QLabel#BrandWordmark {{
    background: transparent;
    color: {text};
    font-size: 13px;
    font-weight: 600;
}}
QLabel#DialogHeading {{
    font-size: 22px;
    font-weight: 600;
    color: {text};
}}
QLabel#CardChip {{
    background: {panel_alt};
    border: 1px solid {line};
    border-radius: 8px;
    padding: 2px 8px;
    color: {text};
    font-size: 11px;
}}
QLabel#CardTitle {{
    color: {text};
    font-size: 13px;
    font-weight: 600;
}}
QFrame#EventCard[selected="true"] {{
    border: 2px solid {accent};
}}
QLabel#MetricPill {{
    background: {panel_alt};
    border: 1px solid {line};
    border-radius: 12px;
    padding: 6px 12px;
    color: {text};
    font-weight: 500;
}}
QLabel {{
    background: transparent;
}}
QLabel#PageTitle {{
    font-size: 20px;
    font-weight: 600;
    color: {text};
}}
QLabel#SectionTitle {{
    font-size: 13px;
    font-weight: 600;
    color: {text};
}}
QLabel#Muted {{
    color: {muted};
}}
QLabel#Danger {{
    color: {danger};
}}
QLabel#Warning {{
    color: {warn};
}}
QLabel#FeedbackInfo {{
    background: {panel_alt};
    border: 1px solid {line};
    border-left: 3px solid {accent};
    border-radius: 8px;
    padding: 8px 12px;
    color: {text};
}}
QLabel#FeedbackWarning {{
    background: {panel_alt};
    border: 1px solid {line};
    border-left: 3px solid {warn};
    border-radius: 8px;
    padding: 8px 12px;
    color: {text};
}}
QLabel#FeedbackError {{
    background: {panel_alt};
    border: 1px solid {line};
    border-left: 3px solid {danger};
    border-radius: 8px;
    padding: 8px 12px;
    color: {text};
}}
QLabel#Mono {{
    font-family: "Cascadia Mono", "Consolas", monospace;
}}
QFrame#Panel, QWidget#Panel {{
    background: {panel};
    border: 1px solid {muted};
    border-radius: 12px;
}}
QFrame#EventCard {{
    background: {panel};
    border: 1px solid {line};
    border-radius: 12px;
}}
QFrame#EventCard:hover {{
    border-color: {muted};
}}
QWidget#Rail {{
    background: {panel};
    border-right: 1px solid {muted};
}}
QWidget#RailBody {{
    background: transparent;
}}
QToolButton#RailToggle {{
    background: transparent;
    border: 1px solid transparent;
    border-radius: 8px;
    padding: 0;
}}
QToolButton#RailToggle:hover {{
    background: {panel_alt};
    border-color: {line};
}}
QToolButton#RailToggle:pressed {{
    background: {line};
}}
QToolButton#RailToggle:focus {{
    border-color: {text};
}}
QLabel#StatusOk {{
    color: {accent};
}}
QLabel#StatusWarn {{
    color: {warn};
}}
QToolButton#RailButton {{
    background: transparent;
    border: 1px solid transparent;
    border-radius: 12px;
    padding: 0;
    color: {muted};
}}
QToolButton#RailButton:hover {{
    background: {panel_alt};
    border-color: {line};
    color: {text};
}}
QToolButton#RailButton:pressed {{
    background: {line};
    color: {text};
}}
QToolButton#RailButton:checked {{
    background: {panel_alt};
    border: 1px solid {muted};
    color: {text};
}}
QToolButton#RailButton:focus {{
    border-color: {text};
}}
QPushButton {{
    background: {panel_alt};
    border: 1px solid {line};
    border-radius: 8px;
    padding: 8px 12px;
    color: {text};
    font-weight: 500;
}}
QPushButton:hover {{
    background: {panel_hover};
    border-color: {muted};
}}
QPushButton:pressed {{
    background: {line};
    border-color: {text};
    color: {text};
}}
QPushButton:focus {{
    border-color: {text};
}}
QPushButton:checked {{
    background: {line};
    border-color: {muted};
    color: {text};
}}
QPushButton:disabled {{
    background: {panel};
    border-color: {line};
    color: {muted};
}}
QPushButton#Primary {{
    background: {primary_fill};
    border-color: {primary_fill};
    color: {on_primary};
    font-weight: 600;
}}
QPushButton#Primary:hover {{
    background: {primary_fill_hover};
    border-color: {primary_fill_hover};
}}
QPushButton#Primary:pressed {{
    background: {primary_fill_pressed};
    border-color: {primary_fill_pressed};
    color: {on_primary};
}}
QPushButton#Primary:focus {{
    border-color: {text};
}}
QPushButton#Danger {{
    background: {panel_alt};
    color: {danger};
    border-color: {danger};
}}
QPushButton#Danger:hover {{
    background: {panel_hover};
    border-color: {danger};
}}
QPushButton#Danger:pressed {{
    background: {line};
    border-color: {text};
    color: {text};
}}
QPushButton#Danger:focus {{
    border-color: {text};
}}
QPushButton#Primary:disabled {{
    background: {panel};
    border-color: {line};
    color: {muted};
}}
QPushButton#Danger:disabled {{
    background: {panel};
    border-color: {line};
    color: {muted};
}}
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QPlainTextEdit, QTextEdit {{
    background: {field};
    border: 1px solid {muted};
    border-radius: 8px;
    padding: 6px 8px;
    selection-background-color: {accent};
    selection-color: {on_accent};
}}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus,
QPlainTextEdit:focus, QTextEdit:focus {{
    border-color: {accent};
}}
QLineEdit:disabled, QComboBox:disabled, QSpinBox:disabled,
QDoubleSpinBox:disabled, QPlainTextEdit:disabled {{
    background: {panel_alt};
    border-color: {line};
    color: {muted};
}}
QComboBox QAbstractItemView {{
    background: {panel};
    border: 1px solid {muted};
    border-radius: 8px;
    selection-background-color: {line};
    selection-color: {text};
}}
QTableWidget, QTableView, QListWidget, QTreeWidget {{
    background: {panel};
    alternate-background-color: {panel_alt};
    border: 1px solid {muted};
    border-radius: 12px;
    gridline-color: {muted};
    selection-background-color: {line};
    selection-color: {text};
}}
QListWidget {{
    padding: 4px;
}}
QListWidget::item {{
    margin: 2px 4px;
    border-radius: 6px;
}}
QListWidget::item, QTableWidget::item {{
    padding: 6px 8px;
}}
QListWidget::item:selected, QTableWidget::item:selected {{
    background: {line};
    color: {text};
}}
QListWidget:focus, QTableWidget:focus, QTableView:focus {{
    border-color: {accent};
}}
QHeaderView::section {{
    background: {panel_alt};
    color: {text};
    border: none;
    border-right: 1px solid {line};
    border-bottom: 1px solid {line};
    padding: 8px;
    font-weight: 600;
}}
QScrollArea {{
    background: transparent;
    border: none;
}}
QSplitter::handle {{
    background: {muted};
    border: none;
}}
QSplitter::handle:horizontal {{
    width: 4px;
}}
QSplitter::handle:vertical {{
    height: 4px;
}}
QSplitter::handle:hover, QSplitter::handle:pressed {{
    background: {text};
}}
QLabel#SnapshotPreview {{
    background: {panel_alt};
    border: 1px solid {muted};
    border-radius: 8px;
    color: {muted};
}}
QWidget#TilePlaceholder {{
    background: {bg};
    border: 1px solid {muted};
    border-radius: 12px;
}}
QScrollBar:vertical {{
    background: {bg};
    width: 10px;
    margin: 0;
}}
QScrollBar::handle:vertical {{
    background: {muted};
    border-radius: 4px;
    min-height: 24px;
}}
QScrollBar::handle:vertical:hover {{
    background: {text};
}}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
    height: 0;
}}
QScrollBar:horizontal {{
    background: {bg};
    height: 10px;
    margin: 0;
}}
QScrollBar::handle:horizontal {{
    background: {muted};
    border-radius: 4px;
    min-width: 24px;
}}
QScrollBar::handle:horizontal:hover {{
    background: {text};
}}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{
    width: 0;
}}
QProgressBar {{
    background: {panel};
    border: 1px solid {muted};
    border-radius: 5px;
    text-align: center;
    color: {muted};
}}
QProgressBar::chunk {{
    background: {accent};
    border-radius: 4px;
}}
QCheckBox {{
    background: transparent;
}}
QCheckBox::indicator {{
    width: 16px;
    height: 16px;
    border: 1px solid {muted};
    border-radius: 4px;
    background: {field};
}}
QCheckBox::indicator:checked {{
    background: {accent};
    border-color: {accent};
    image: url("{check}");
}}
QCheckBox::indicator:checked:disabled {{
    background: {line};
    border-color: {line};
}}
QCheckBox::indicator:focus {{
    border-color: {text};
}}
QRadioButton {{
    background: transparent;
}}
QRadioButton::indicator {{
    width: 14px;
    height: 14px;
    border: 1px solid {muted};
    border-radius: 7px;
    background: {field};
}}
QRadioButton::indicator:checked {{
    background: {accent};
    border-color: {accent};
}}
QRadioButton::indicator:focus {{
    border-color: {text};
}}
QSlider::groove:horizontal {{
    background: {line};
    height: 2px;
}}
QSlider::handle:horizontal {{
    background: {accent};
    width: 12px;
    margin: -5px 0;
    border-radius: 6px;
}}
QToolTip {{
    background: {panel};
    color: {text};
    border: 1px solid {muted};
    border-radius: 6px;
    padding: 4px 8px;
}}
QMenu {{
    background: {panel};
    border: 1px solid {muted};
    border-radius: 8px;
}}
QMenu::item {{
    padding: 6px 20px;
}}
QMenu::item:selected {{
    background: {panel_alt};
    color: {text};
}}
QStatusBar {{
    background: {panel};
    color: {muted};
    border-top: 1px solid {muted};
}}
"""
    return base.format(**colors)
