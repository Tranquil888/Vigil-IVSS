from vigil.app import main, should_show_window


def test_main_reports_a_broken_config_without_starting_qt(tmp_path, monkeypatch, capsys):
    broken = tmp_path / "config.toml"
    broken.write_text("this is not = valid toml", encoding="utf-8")
    monkeypatch.setenv("VIGIL_CONFIG", str(broken))

    code = main([])

    assert code == 2
    assert "not valid TOML" in capsys.readouterr().err


def test_default_start_shows_the_window():
    assert should_show_window(False, console_attached=False, tray_available=True)


def test_console_launch_shows_the_window_even_when_minimized_is_saved():
    # A terminal launch is an explicit request to see the app. Starting
    # hidden here looks like the app failed to launch.
    assert should_show_window(True, console_attached=True, tray_available=True)


def test_background_launch_uses_the_tray_when_it_exists():
    assert not should_show_window(True, console_attached=False, tray_available=True)


def test_background_launch_shows_the_window_without_a_tray():
    # With no tray there is no way to restore a hidden window.
    assert should_show_window(True, console_attached=False, tray_available=False)


def test_exception_hook_redacts_credentials_on_stderr(capsys):
    import logging
    import sys

    from vigil.app import install_exception_hook

    previous = sys.excepthook
    logger = logging.getLogger("vigil-test-hook")
    logger.addHandler(logging.NullHandler())
    logger.propagate = False
    try:
        install_exception_hook(logger)
        try:
            raise RuntimeError("camera rtsp://operator:s3cret@10.0.0.5/stream failed")
        except RuntimeError:
            sys.excepthook(*sys.exc_info())
    finally:
        sys.excepthook = previous
    captured = capsys.readouterr()
    assert "s3cret" not in captured.err
    assert "operator" not in captured.err
    assert "rtsp://10.0.0.5/stream" in captured.err


def test_app_main_reports_missing_gui_extra_cleanly(tmp_path):
    import os
    import subprocess
    import sys

    config = tmp_path / "config.toml"
    config.write_text("", encoding="utf-8")
    env = dict(
        os.environ,
        VIGIL_CONFIG=str(config),
        VIGIL_DATA_DIR=str(tmp_path / "data"),
    )
    code = (
        "import sys; sys.modules['PySide6'] = None; "
        "from vigil.app import main; raise SystemExit(main([]))"
    )
    result = subprocess.run(
        [sys.executable, "-c", code],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 2, result.stderr
    combined = (result.stdout + result.stderr).lower()
    assert "gui" in combined
    assert "pip install" in combined


def test_app_main_accepts_explicit_paths_without_gui_extra(tmp_path):
    import os
    import subprocess
    import sys

    config = tmp_path / "config.toml"
    config.write_text("", encoding="utf-8")
    env = dict(os.environ, VIGIL_DATA_DIR=str(tmp_path / "data-env"))
    code = (
        "import sys; sys.modules['PySide6'] = None; "
        "from vigil.app import main; "
        "raise SystemExit(main([], config_path=%r, data_path=%r))"
        % (str(config), str(tmp_path / "data"))
    )
    result = subprocess.run(
        [sys.executable, "-c", code],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 2, result.stderr
    combined = (result.stdout + result.stderr).lower()
    assert "gui" in combined
    assert "pip install" in combined
    assert "nameerror" not in combined
