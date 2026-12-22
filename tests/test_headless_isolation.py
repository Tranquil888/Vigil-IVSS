import subprocess
import sys


def test_importing_cli_does_not_import_qt():
    code = (
        "import sys; import vigil.cli, vigil.server, vigil.core.app_context; "
        "assert 'PySide6' not in sys.modules, sorted(m for m in sys.modules if 'PySide' in m); "
        "print('headless-ok')"
    )
    result = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stderr
    assert "headless-ok" in result.stdout
