from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_systemd_unit_runs_headless_cli_with_clean_lifecycle():
    text = (ROOT / "deploy" / "systemd" / "vigil.service").read_text(
        encoding="utf-8"
    )
    for expected in (
        "Type=simple",
        "User=vigil",
        "Group=vigil",
        "WorkingDirectory=/opt/vigil",
        "Environment=VIGIL_CONFIG=/etc/vigil/config.toml",
        "Environment=VIGIL_DATA_DIR=/var/lib/vigil",
        "Environment=VIGIL_LOG_STDERR=1",
        "ExecStart=/opt/vigil/.venv/bin/vigil serve",
        "ExecReload=/bin/kill -HUP $MAINPID",
        "Restart=on-failure",
        "KillSignal=SIGTERM",
        "StateDirectory=vigil",
        "ConfigurationDirectory=vigil",
        "WantedBy=multi-user.target",
    ):
        assert expected in text
    assert "PrivateDevices=yes" not in text


def test_install_script_is_headless_only_and_builds_dlib_without_gui():
    text = (ROOT / "deploy" / "install_linux.sh").read_text(encoding="utf-8")
    assert text.startswith("#!/bin/sh")
    assert "set -eu" in text
    assert "python3-venv" in text
    assert "libopenblas-dev" in text
    assert "liblapack-dev" in text
    assert "DLIB_NO_GUI_SUPPORT=ON" in text
    assert "pyside6" not in text.lower()
    assert "useradd --system" in text
    assert "fetch_models.py" in text
    assert "/etc/systemd/system/vigil.service" in text
    assert "systemctl daemon-reload" in text
    assert "systemctl enable --now vigil" in text
    assert "id -u" in text
