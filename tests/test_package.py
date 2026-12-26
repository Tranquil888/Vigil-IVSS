from pathlib import Path

import vigil

ROOT = Path(__file__).resolve().parents[1]


def test_version_is_exposed():
    assert vigil.__version__ == "3.3.2"


def test_release_version_is_synced_across_metadata_and_packaging():
    version = vigil.__version__
    pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    readme = (ROOT / "README.MD").read_text(encoding="utf-8")
    iss = (ROOT / "packaging" / "vigil.iss").read_text(encoding="utf-8")
    portable = (ROOT / "scripts" / "build_portable.ps1").read_text(encoding="utf-8")
    installer = (ROOT / "scripts" / "build_installer.ps1").read_text(encoding="utf-8")
    security = (ROOT / "SECURITY.md").read_text(encoding="utf-8")
    assert ('version = "%s"' % version) in pyproject
    assert ("Version %s" % version) in readme
    assert ('version-%s-' % version) in readme
    assert ('#define MyAppVersion "%s"' % version) in iss
    assert ('[string]$Version = "%s"' % version) in portable
    assert ('[string]$Version = "%s"' % version) in installer
    major_minor = ".".join(version.split(".")[:2])
    assert ("| %s.x | Yes |" % major_minor) in security
