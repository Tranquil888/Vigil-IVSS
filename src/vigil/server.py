"""Foreground headless service loop. Managed by systemd or run from a terminal."""

from __future__ import annotations

import logging
import signal
import sys
import threading
from pathlib import Path
from typing import Callable, Dict, Optional

from .backup import apply_pending_restore
from .config.loader import ConfigError, default_config_path, load_config
from .core.app_context import AppContext
from .paths import data_dir, db_path, log_dir
from .telemetry.logging_setup import prune_old_logs, setup_logging
from .telemetry.redaction import redact_text

log = logging.getLogger(__name__)


def serve_context(
    context,
    config_path: Path,
    stop_event: threading.Event,
    reload_event: threading.Event,
    poll_s: float = 0.5,
) -> None:
    """Wait for stop/reload events and forward reloads to the context."""
    while not stop_event.wait(poll_s):
        if not reload_event.is_set():
            continue
        reload_event.clear()
        try:
            summary = context.reload_config(Path(config_path))
        except Exception:
            log.exception(
                "config reload failed",
                extra={"event": "server.reload_failed"},
            )
        else:
            log.info(
                "config reloaded",
                extra={"event": "server.reloaded", "detail": summary},
            )


def install_signal_handlers(
    stop_event: threading.Event, reload_event: threading.Event
) -> Dict[int, object]:
    """Install SIGTERM/SIGINT stop and SIGHUP reload handlers."""
    previous: Dict[int, object] = {}

    def on_stop(_signum, _frame) -> None:
        stop_event.set()

    def on_reload(_signum, _frame) -> None:
        reload_event.set()

    handle_signals = [getattr(signal, name, None) for name in ("SIGTERM", "SIGINT")]
    reload_signal = getattr(signal, "SIGHUP", None)
    for signum in handle_signals:
        if signum is None:
            continue
        try:
            previous[signum] = signal.signal(signum, on_stop)
        except (ValueError, OSError):
            continue
    if reload_signal is not None:
        try:
            previous[reload_signal] = signal.signal(reload_signal, on_reload)
        except (ValueError, OSError):
            pass
    return previous


def restore_signal_handlers(previous: Dict[int, object]) -> None:
    for signum, handler in previous.items():
        try:
            signal.signal(signum, handler)
        except (ValueError, OSError):
            continue


def run_server(
    config_path: Optional[Path] = None,
    data_path: Optional[Path] = None,
    *,
    context_factory: Callable[..., object] = AppContext,
    install_signals: bool = True,
    stop_event: Optional[threading.Event] = None,
    reload_event: Optional[threading.Event] = None,
) -> int:
    """Run Vigil headlessly until SIGTERM/SIGINT. Returns a process exit code."""
    target = Path(config_path) if config_path is not None else default_config_path()
    try:
        config = load_config(target)
    except ConfigError as err:
        print("Vigil: %s" % redact_text(str(err)), file=sys.stderr)
        return 2

    root = Path(data_path) if data_path is not None else data_dir(config)
    try:
        setup_logging(
            log_dir(config, root),
            level=config.app.log_level,
            force=True,
        )
        prune_old_logs(log_dir(config, root), config.storage.log_retention_days)
    except Exception as err:
        print("Vigil: could not set up logging: %s" % err, file=sys.stderr)
        return 1
    try:
        restored = apply_pending_restore(db_path(config, root))
        if restored:
            log.info(
                "pending backup restore processed",
                extra={"event": "backup.restore_processed", "detail": restored},
            )
    except Exception:
        log.exception(
            "pending backup restore failed",
            extra={"event": "backup.restore_failed"},
        )

    stop = stop_event if stop_event is not None else threading.Event()
    reload_requested = (
        reload_event if reload_event is not None else threading.Event()
    )
    previous: Dict[int, object] = {}
    context = None
    try:
        context = context_factory(config, data_path=root)
        try:
            context.config_path = target
        except Exception:
            pass
        if install_signals:
            previous = install_signal_handlers(stop, reload_requested)
        context.start()
        log.info(
            "server started",
            extra={
                "event": "server.started",
                "detail": {
                    "config": str(target),
                    "data_dir": str(root),
                    "cameras": len(config.cameras),
                },
            },
        )
        serve_context(context, target, stop, reload_requested)
        return 0
    except Exception as err:
        log.exception("server failed", extra={"event": "server.failed"})
        print(
            "Vigil: server failed: %s" % redact_text(str(err)), file=sys.stderr
        )
        return 1
    finally:
        if install_signals:
            restore_signal_handlers(previous)
        if context is not None:
            try:
                context.shutdown(timeout=10.0)
            except Exception:
                log.exception("server shutdown failed", extra={"event": "server.shutdown_failed"})
        log.info("server stopped", extra={"event": "server.stopped"})
