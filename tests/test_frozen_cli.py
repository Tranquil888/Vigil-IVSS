"""Frozen Windows/Linux CLI entry expectations."""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_frozen_cli_entry_exists_in_spec():
    entry = ROOT / "packaging" / "cli_entry.py"
    assert entry.is_file()
    assert "vigil.cli" in entry.read_text(encoding="utf-8")
    assert "main" in entry.read_text(encoding="utf-8")
    spec = (ROOT / "packaging" / "vigil.spec").read_text(encoding="utf-8")
    assert "cli_entry.py" in spec
    assert "vigil-cli" in spec
    assert "console=True" in spec
    assert "av" in spec
