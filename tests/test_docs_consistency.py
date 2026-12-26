"""Documentation truth checks for capability matrix and version/link parity."""

from __future__ import annotations

import re
from pathlib import Path

import tomlkit

ROOT = Path(__file__).resolve().parents[1]


def test_version_and_capability_matrix_are_consistent():
    import vigil

    project = tomlkit.parse((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert project["project"]["version"] == vigil.__version__
    matrix = ROOT / "docs" / "capability-matrix.md"
    assert matrix.is_file()
    text = matrix.read_text(encoding="utf-8")
    for phrase in (
        "Windows frozen bundle",
        "Docker",
        "Linux native installer",
        "TOTP",
        "validated: false",
        "remaining verified gaps",
    ):
        assert phrase.lower() in text.lower(), phrase


def test_key_docs_links_resolve_and_stale_claims_are_gone():
    docs = [
        ROOT / "README.MD",
        ROOT / "docs" / "README.md",
        ROOT / "docs" / "capability-matrix.md",
        ROOT / "docs" / "real-world-usage.md",
        ROOT / "docs" / "security-review.md",
        ROOT / "docs" / "architecture.md",
        ROOT / "docs" / "development.md",
        ROOT / "docs" / "releases" / "3.3.2.md",
        ROOT / "docs" / "releases" / "3.3.1.md",
        ROOT / "docs" / "releases" / "3.3.0.md",
        ROOT / "docs" / "releases" / "3.4.0.md",
        ROOT / "docs" / "releases" / "3.5.0.md",
        ROOT / "docs" / "releases" / "3.6.0.md",
    ]
    link = re.compile(r"\[[^\]]+\]\(([^)#]+)(?:#[^)]+)?\)")
    for path in docs:
        text = path.read_text(encoding="utf-8")
        for target in link.findall(text):
            if target.startswith(("http://", "https://", "mailto:")):
                continue
            resolved = (path.parent / target).resolve()
            assert resolved.exists(), "%s -> missing link %s" % (path, target)
        assert "TODO" not in text and "TBD" not in text, path
    readme_text = (ROOT / "README.MD").read_text(encoding="utf-8")
    for src in re.findall(r'<img[^>]+src="([^"]+)"', readme_text):
        if src.startswith(("http://", "https://", "mailto:")):
            continue
        assert (ROOT / src).is_file(), "README image missing: %s" % src
    for src in re.findall(r"!\[[^\]]*\]\(([^)]+)\)", readme_text):
        if src.startswith(("http://", "https://", "mailto:")):
            continue
        assert (ROOT / src).is_file(), "README screenshot missing: %s" % src
    usage = (ROOT / "docs" / "real-world-usage.md").read_text(encoding="utf-8")
    assert "No TOTP/2FA yet" not in usage
    assert "2FA and enterprise SSO are absent" not in usage
    assert "currently uses the OpenCV re-encode path" not in usage
    assert "optical spoofing" in usage.lower()
    security = (ROOT / "docs" / "security-review.md").read_text(encoding="utf-8")
    assert "No TOTP/2FA yet" not in security
    assert "allowed_hosts" in security
