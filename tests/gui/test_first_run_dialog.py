"""First-run desktop setup dialog."""

from __future__ import annotations


def test_first_run_dialog_creates_admin_and_enables_web(qapp, tmp_path):
    from vigil.config.loader import load_config
    from vigil.first_run import needs_first_run
    from vigil.gui.setup_dialog import FirstRunDialog

    config_path = tmp_path / "config.toml"
    data_dir = tmp_path / "data"
    dialog = FirstRunDialog(config_path, data_dir)
    try:
        assert dialog.username_input.text() == "admin"
        assert dialog.web_checkbox.isChecked() is True
        assert dialog.recording_checkbox.isChecked() is True
        assert dialog.face_checkbox.isChecked() is False
        assert dialog.password_input.echoMode().name == "Password"

        dialog.username_input.setText("owner")
        dialog.password_input.setText("password123")
        dialog.confirm_input.setText("different")
        dialog._submit()
        assert dialog.result_data is None
        assert dialog.error_label.isVisible() or dialog.error_label.text()

        dialog.confirm_input.setText("password123")
        dialog._submit()
        assert dialog.result_data is not None
        assert dialog.result_data.username == "owner"
        assert needs_first_run(config_path, data_dir) is False
        cfg = load_config(config_path)
        assert cfg.api.enabled is True
        assert cfg.record.enabled is True
        assert cfg.face.detector == "none"
    finally:
        dialog.close()


def test_first_run_dialog_can_disable_web_and_recording(qapp, tmp_path):
    from vigil.config.loader import load_config
    from vigil.gui.setup_dialog import FirstRunDialog

    dialog = FirstRunDialog(tmp_path / "config.toml", tmp_path / "data")
    try:
        dialog.password_input.setText("password123")
        dialog.confirm_input.setText("password123")
        dialog.web_checkbox.setChecked(False)
        dialog.recording_checkbox.setChecked(False)
        dialog._submit()
        assert dialog.result_data is not None
        cfg = load_config(tmp_path / "config.toml")
        assert cfg.api.enabled is False
        assert cfg.record.enabled is False
        assert dialog.result_data.web_url == ""
    finally:
        dialog.close()
