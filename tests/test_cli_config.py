import io
import json
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from vigil.cli import main
from vigil.config.models import CameraConfig, VigilConfig


def run_cli(argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = main(argv)
    return code, out.getvalue(), err.getvalue()


def test_cli_help_and_config_path(tmp_path):
    code, out, err = run_cli(["--help"])
    assert code == 0
    assert "serve" in out
    assert "doctor" in out
    code, out, err = run_cli(
        ["config", "path", "--config", str(tmp_path / "c.toml")]
    )
    assert code == 0
    assert str(tmp_path / "c.toml") in out


def test_config_validate_reports_bad_toml(tmp_path):
    broken = tmp_path / "config.toml"
    broken.write_text("[inference\n", encoding="utf-8")
    code, out, err = run_cli(["config", "validate", "--config", str(broken)])
    assert code == 2
    assert "not valid TOML" in err


def test_config_validate_reports_camera_count(tmp_path):
    config = tmp_path / "config.toml"
    config.write_text(
        '[[cameras]]\nid = "front"\nname = "Front"\nsource = "0"\n',
        encoding="utf-8",
    )
    code, out, err = run_cli(
        ["config", "validate", "--config", str(config), "--json"]
    )
    assert code == 0, err
    data = json.loads(out)
    assert data["cameras"] == 1
    assert data["enabled"] == 1


def test_config_validate_reports_missing_vault_secret(tmp_path):
    config = tmp_path / "config.toml"
    config.write_text(
        '[[cameras]]\nid = "front"\nname = "Front"\nsource = "vault"\n',
        encoding="utf-8",
    )
    code, out, err = run_cli(
        [
            "config",
            "validate",
            "--config",
            str(config),
            "--data-dir",
            str(tmp_path / "data"),
        ]
    )
    assert code == 2
    assert "front" in err


def test_secrets_set_list_delete_round_trip(tmp_path, monkeypatch):
    data = tmp_path / "data"
    config = tmp_path / "config.toml"
    config.write_text("", encoding="utf-8")
    monkeypatch.setattr("sys.stdin", io.StringIO("rtsp://u:p@host/s\n"))
    code, out, err = run_cli(
        [
            "secrets",
            "set",
            "front",
            "--stdin",
            "--config",
            str(config),
            "--data-dir",
            str(data),
        ]
    )
    assert code == 0, err
    code, out, err = run_cli(
        [
            "secrets",
            "list",
            "--config",
            str(config),
            "--data-dir",
            str(data),
        ]
    )
    assert code == 0
    assert "front" in out
    assert "rtsp://" not in out
    code, out, err = run_cli(
        [
            "secrets",
            "delete",
            "front",
            "--config",
            str(config),
            "--data-dir",
            str(data),
        ]
    )
    assert code == 0


def test_secrets_set_rejects_the_url_argument(tmp_path):
    config = tmp_path / "config.toml"
    config.write_text("", encoding="utf-8")
    code, out, err = run_cli(
        [
            "secrets",
            "set",
            "front",
            "--url",
            "rtsp://u:p@host/s",
            "--config",
            str(config),
            "--data-dir",
            str(tmp_path / "data"),
        ]
    )
    assert code == 2
    assert "required" in err or "unrecognized" in err
    code, out, err = run_cli(["secrets", "set", "--help"])
    assert code == 0
    assert "--url" not in out
    assert "--stdin" in out


def test_doctor_json_uses_context_report(tmp_path):
    from tests.support import FakeBackend
    from vigil.core.app_context import AppContext

    config = tmp_path / "config.toml"
    config.write_text("", encoding="utf-8")

    def factory(cfg, data_path=None):
        return AppContext(cfg, data_path=data_path, backend=FakeBackend())

    out = io.StringIO()
    with redirect_stdout(out):
        code = main(
            [
                "doctor",
                "--config",
                str(config),
                "--data-dir",
                str(tmp_path / "data"),
                "--json",
            ],
            context_factory=factory,
        )
    assert code == 0
    data = json.loads(out.getvalue())
    assert "backend" in data and "paths" in data


def test_gui_command_forwards_config_and_data_path(tmp_path, monkeypatch):
    import vigil.app

    captured = {}

    def fake_main(argv=None, *, config_path=None, data_path=None):
        captured["argv"] = argv
        captured["config_path"] = config_path
        captured["data_path"] = data_path
        return 0

    monkeypatch.setattr(vigil.app, "main", fake_main)
    config = tmp_path / "c.toml"
    data = tmp_path / "data"
    code, out, err = run_cli(
        ["gui", "--config", str(config), "--data-dir", str(data)]
    )
    assert code == 0, err
    assert captured == {
        "argv": [],
        "config_path": config,
        "data_path": data,
    }


def test_common_options_work_between_group_and_action(tmp_path):
    config = tmp_path / "c.toml"
    config.write_text("", encoding="utf-8")
    code, out, err = run_cli(
        [
            "people",
            "--config",
            str(config),
            "--data-dir",
            str(tmp_path / "data"),
            "list",
            "--json",
        ]
    )
    assert code == 0, err
    assert json.loads(out) == []
