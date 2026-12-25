import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402

try:
    from PySide6.QtWidgets import QApplication
except ModuleNotFoundError:
    # Keep non-GUI CI jobs (for example `pytest -m browser`) from failing at
    # collection time when the optional Qt dependency is not installed.
    collect_ignore_glob = ["test_*.py"]
else:

    @pytest.fixture(scope="session")
    def qapp():
        application = QApplication.instance()
        if application is None:
            application = QApplication([])
        yield application
