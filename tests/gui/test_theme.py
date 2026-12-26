import re
from pathlib import Path

import pytest

from vigil.gui.theme import (
    DARK,
    LIGHT,
    PALETTES,
    TEXT_PAIRS,
    build_theme,
    contrast_ratio,
    palette,
)


def _rgb(hex_color: str):
    text = hex_color.lstrip("#")
    return int(text[0:2], 16), int(text[2:4], 16), int(text[4:6], 16)


@pytest.mark.parametrize("scheme", ["dark", "light"])
def test_every_palette_token_reaches_the_stylesheet(scheme):
    qss = build_theme(scheme)
    for token, value in PALETTES[scheme].items():
        assert value in qss, "%s is missing from the %s theme" % (token, scheme)


@pytest.mark.parametrize("scheme", ["dark", "light"])
def test_all_text_pairs_meet_wcag_aa(scheme):
    colors = PALETTES[scheme]
    for foreground, background in TEXT_PAIRS:
        ratio = contrast_ratio(colors[foreground], colors[background])
        assert ratio >= 4.5, "%s on %s is %.2f:1 in %s" % (
            foreground,
            background,
            ratio,
            scheme,
        )


@pytest.mark.parametrize("scheme", ["dark", "light"])
def test_every_corner_is_tightly_rounded(scheme):
    qss = build_theme(scheme)
    for value in re.findall(r"border-radius:\s*([^;]+);", qss):
        text = value.strip()
        assert text.endswith("px"), "unexpected radius %r in %s" % (text, scheme)
        assert 0 < int(text[:-2]) <= 16, "radius %r out of range in %s" % (
            text,
            scheme,
        )
    assert "drawRoundedRect" not in qss


@pytest.mark.parametrize("scheme", ["dark", "light"])
def test_no_shadows_or_gradients(scheme):
    qss = build_theme(scheme)
    for banned in ("box-shadow", "drop-shadow", "qlineargradient", "qradialgradient"):
        assert banned not in qss.lower()


@pytest.mark.parametrize("scheme", ["dark", "light"])
def test_palette_is_grayscale_plus_green_and_red(scheme):
    colors = PALETTES[scheme]
    for token in (
        "bg",
        "panel",
        "panel_alt",
        "panel_hover",
        "field",
        "line",
        "text",
        "muted",
        "primary_fill",
        "primary_fill_hover",
        "primary_fill_pressed",
        "on_primary",
    ):
        red, green, blue = _rgb(colors[token])
        assert max(red, green, blue) - min(red, green, blue) <= 16, (
            "%s is not neutral in %s" % (token, scheme)
        )
    for token in ("accent", "accent_fill"):
        red, green, blue = _rgb(colors[token])
        assert green > red and green > blue, "%s is not green in %s" % (token, scheme)
    for token in ("warn", "danger"):
        red, green, blue = _rgb(colors[token])
        assert red > green and red > blue, "%s is not red in %s" % (token, scheme)


@pytest.mark.parametrize("scheme", ["dark", "light"])
def test_no_blue_or_purple_tokens(scheme):
    for token, value in PALETTES[scheme].items():
        red, green, blue = _rgb(value)
        assert not (blue > red + 8 and blue > green + 8), (
            "%s uses a blue or purple tone in %s" % (token, scheme)
        )


def test_unknown_scheme_is_rejected():
    with pytest.raises(ValueError):
        build_theme("sepia")


@pytest.mark.parametrize("scheme", ["dark", "light"])
def test_check_indicator_has_a_real_image(scheme):
    qss = build_theme(scheme)
    assert "check-%s.png" % scheme in qss
    icon = Path(__file__).parents[2] / "src" / "vigil" / "gui" / "resources" / (
        "check-%s.png" % scheme
    )
    assert icon.is_file()
    assert icon.stat().st_size > 0


def _rule(qss: str, header: str) -> str:
    assert header in qss, "missing rule %r" % header
    return qss.split(header, 1)[1].split("}", 1)[0]


@pytest.mark.parametrize("scheme", ["dark", "light"])
def test_high_contrast_fields_panels_and_grids_use_the_bright_border(scheme):
    qss = build_theme(scheme)
    border = palette(scheme)["muted"]

    inputs = _rule(
        qss,
        "QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QPlainTextEdit, "
        "QTextEdit {",
    )
    assert "border: 1px solid %s" % border in inputs

    panel = _rule(qss, "QFrame#Panel, QWidget#Panel {")
    assert "border: 1px solid %s" % border in panel

    tables = _rule(qss, "QTableWidget, QTableView, QListWidget, QTreeWidget {")
    assert "border: 1px solid %s" % border in tables
    assert "gridline-color: %s" % border in tables

    splitter = _rule(qss, "QSplitter::handle {")
    assert "background: %s" % border in splitter

    checkbox = _rule(qss, "QCheckBox::indicator {")
    assert "border: 1px solid %s" % border in checkbox


@pytest.mark.parametrize("scheme", ["dark", "light"])
def test_disabled_primary_and_danger_buttons_look_disabled(scheme):
    qss = build_theme(scheme)
    colors = palette(scheme)
    for selector in (
        "QPushButton#Primary:disabled {",
        "QPushButton#Danger:disabled {",
    ):
        block = _rule(qss, selector)
        assert "background: %s" % colors["panel"] in block
        assert "border-color: %s" % colors["line"] in block
        assert "color: %s" % colors["muted"] in block


def test_theme_color_palette_matches_graphite_theme():
    assert DARK == {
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
    assert LIGHT == {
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
