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
        "UMask=0077",
        "CapabilityBoundingSet=",
        "ProtectKernelTunables=yes",
        "ProtectKernelModules=yes",
        "ProtectControlGroups=yes",
        "ProtectClock=yes",
        "ProtectHostname=yes",
        "RestrictSUIDSGID=yes",
        "RestrictNamespaces=yes",
        "LockPersonality=yes",
        "AmbientCapabilities=",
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
    assert "runuser -u vigil" in text
    assert "id -u" in text
    assert "mktemp -d" in text
    assert "-perm /022" in text
    assert "-user 0" in text
    assert "-maxdepth 0" in text
    assert "chown -R root:vigil /opt/vigil" in text
    assert "chown -R vigil:vigil /var/lib/vigil" in text
    assert "chgrp -R vigil" in text
    assert "chown -R vigil:vigil /opt/vigil" not in text
    assert "chmod 0640" in text
    assert "chmod 0750 /etc/vigil" in text


def test_build_script_mentions_the_gui_extra():
    text = (ROOT / "scripts" / "build_cpu.ps1").read_text(encoding="utf-8")
    assert 'pip install -e `".[gui,dev]`"' in text
    assert "[gui,record,onnx,mqtt]" in text


def test_linux_installer_installs_media_and_recording_extras():
    text = (ROOT / "deploy" / "install_linux.sh").read_text(encoding="utf-8")
    assert "ffmpeg" in text
    assert "[record,onnx,mqtt]" in text


def test_ci_runs_cli_smoke_on_arm64_too():
    text = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert text.count("name: CLI and server smoke test") == 2


def test_linux_docs_run_cli_as_the_service_user():
    text = (ROOT / "docs" / "linux-server.md").read_text(encoding="utf-8")
    assert "sudo -u vigil" in text
    assert "root-owned" in text.lower()


def test_ci_covers_insightface_cpu_on_windows_and_linux():
    text = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert "insightface-cpu:" in text
    assert "windows-latest" in text
    assert "ubuntu-24.04" in text
    assert "buffalo_sc" in text
    assert "MODEL.LICENSE.txt" in text
    assert "insightface-cpu-smoke-ok" in text
