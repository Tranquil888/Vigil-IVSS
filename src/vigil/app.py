"""Process entry point. Qt starts before any worker thread does."""

from __future__ import annotations

import logging
import multiprocessing
import sys
import traceback
from pathlib import Path
from typing import Optional, Sequence

from .backup import apply_pending_restore
from .config.loader import ConfigError, default_config_path, load_config
from .core.app_context import AppContext
from .paths import data_dir, db_path, log_dir
from .telemetry.logging_setup import prune_old_logs, setup_logging
from .telemetry.redaction import redact_text

log = logging.getLogger(__name__)


def install_exception_hook(logger: logging.Logger) -> None:
    def hook(exc_type, exc_value, exc_tb) -> None:
        if issubclass(exc_type, KeyboardInterrupt):
            sys.__excepthook__(exc_type, exc_value, exc_tb)
            return
        logger.error(
            "unhandled exception",
            exc_info=(exc_type, exc_value, exc_tb),
            extra={"event": "app.unhandled"},
        )
        sys.stderr.write(
            redact_text(
                "".join(traceback.format_exception(exc_type, exc_value, exc_tb))
            )
        )

    sys.excepthook = hook


def has_console() -> bool:
    """True when the process owns a console window, as in a terminal launch.

    Autostart entries and shortcuts usually run without a console. A terminal
    launch is an explicit request to see the app, so it should not be silent.
    """
    if sys.platform == "win32":
        try:
            import ctypes

            get_console_window = ctypes.windll.kernel32.GetConsoleWindow
            get_console_window.restype = ctypes.c_void_p
            return bool(get_console_window())
        except Exception:
            return False
    try:
        return bool(sys.stdout is not None and sys.stdout.isatty())
    except Exception:
        return False


def should_show_window(
    start_minimized: bool, console_attached: bool, tray_available: bool
) -> bool:
    """Decide whether the main window opens at startup.

    ``start_minimized`` only has a safe meaning when there is a tray icon to
    restore the window from, and an explicit console launch always wins. A
    hidden window with no way back looks exactly like a failed launch.
    """
    if not start_minimized:
        return True
    return bool(console_attached or not tray_available)


def main(
    argv: Optional[Sequence[str]] = None,
    *,
    config_path: Optional[Path] = None,
    data_path: Optional[Path] = None,
) -> int:
    multiprocessing.freeze_support()

    target = Path(config_path) if config_path is not None else default_config_path()
    try:
        config = load_config(target)
    except ConfigError as err:
        print("Vigil: %s" % redact_text(str(err)), file=sys.stderr)
        return 2

    logger = setup_logging(
        log_dir(config, data_path), level=config.app.log_level, force=True
    )
    prune_old_logs(log_dir(config, data_path), config.storage.log_retention_days)
    install_exception_hook(logger)
    root = Path(data_path) if data_path is not None else data_dir(config)
    try:
        restored = apply_pending_restore(db_path(config, root))
        if restored:
            logger.info(
                "pending backup restore processed",
                extra={"event": "backup.restore_processed", "detail": restored},
            )
    except Exception:
        logger.exception(
            "pending backup restore failed",
            extra={"event": "backup.restore_failed"},
        )

    try:
        from PySide6.QtWidgets import QApplication, QDialog

        from .gui.shell import MainWindow
    except ModuleNotFoundError as err:
        if "PySide6" in str(err) or "PySide6" in str(getattr(err, "name", "")):
            print(
                "Vigil: the GUI extra is not installed. "
                "Install it with: pip install 'vigil[gui]'",
                file=sys.stderr,
            )
            return 2
        raise

    raw_argv = list(argv) if argv is not None else list(sys.argv)
    web_mode = "--web" in raw_argv
    qt_argv = [item for item in raw_argv if item != "--web"]
    application = QApplication(qt_argv)
    application.setApplicationName("Vigil")

    try:
        from .first_run import needs_first_run

        needs_setup = needs_first_run(target, data_path)
    except Exception as err:
        print("Vigil: %s" % redact_text(str(err)), file=sys.stderr)
        return 2
    if needs_setup:
        from .gui.setup_dialog import FirstRunDialog

        dialog = FirstRunDialog(target, data_path)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return 0
        try:
            config = load_config(target)
        except ConfigError as err:
            print("Vigil: %s" % redact_text(str(err)), file=sys.stderr)
            return 2

    context = AppContext(config, data_path=data_path, config_path=target)
    window = MainWindow(context, config, config_path=target)
    console = has_console()
    if should_show_window(
        config.app.start_minimized, console, window.tray.available
    ):
        if config.app.start_minimized:
            logger.info(
                "start_minimized ignored (console=%s, tray=%s)"
                % (console, window.tray.available),
                extra={"event": "app.start_minimized_ignored"},
            )
        window.show()
        application.processEvents()
    else:
        logger.info(
            "starting minimized to the tray",
            extra={"event": "app.start_minimized"},
        )
    context.start()
    if web_mode:
        window.open_web_ui()

    try:
        return int(application.exec())
    finally:
        context.shutdown()


if __name__ == "__main__":  # pragma: no cover - process entry
    raise SystemExit(main())
