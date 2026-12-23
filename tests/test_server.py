import threading
import time
from pathlib import Path

from vigil.server import run_server, serve_context


class FakeContext:
    def __init__(self):
        self.started = False
        self.shutdown_called = False
        self.reloads = []
        self.fail_reload = False

    def start(self):
        self.started = True
        return self

    def shutdown(self, timeout=5.0):
        self.shutdown_called = True

    def reload_config(self, path):
        if self.fail_reload:
            raise ValueError("bad config")
        self.reloads.append(Path(path))
        return {"cameras": 0, "cameras_rebuilt": False, "backend_rebuilt": False}


def wait_for(predicate, timeout=2.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return False


def test_serve_context_reloads_on_event_and_stops_cleanly(tmp_path):
    context = FakeContext()
    stop = threading.Event()
    reload_event = threading.Event()
    thread = threading.Thread(
        target=serve_context,
        args=(context, tmp_path / "config.toml", stop, reload_event),
        kwargs={"poll_s": 0.01},
    )
    thread.start()
    reload_event.set()
    assert wait_for(lambda: bool(context.reloads))
    stop.set()
    thread.join(2.0)
    assert not thread.is_alive()
    assert context.reloads == [tmp_path / "config.toml"]
    assert context.shutdown_called is False


def test_serve_context_survives_a_failed_reload(tmp_path):
    context = FakeContext()
    context.fail_reload = True
    stop = threading.Event()
    reload_event = threading.Event()
    thread = threading.Thread(
        target=serve_context,
        args=(context, tmp_path / "config.toml", stop, reload_event),
        kwargs={"poll_s": 0.01},
    )
    thread.start()
    reload_event.set()
    time.sleep(0.05)
    assert thread.is_alive()
    stop.set()
    thread.join(2.0)
    assert not thread.is_alive()


def test_run_server_returns_2_for_broken_config(tmp_path):
    broken = tmp_path / "config.toml"
    broken.write_text("[inference\n", encoding="utf-8")

    code = run_server(broken, tmp_path / "data", install_signals=False)

    assert code == 2


def test_run_server_starts_and_shuts_down_injected_context(tmp_path):
    stop = threading.Event()
    stop.set()
    context = FakeContext()

    code = run_server(
        tmp_path / "config.toml",
        tmp_path / "data",
        context_factory=lambda config, data_path=None: context,
        install_signals=False,
        stop_event=stop,
    )

    assert code == 0
    assert context.started is True
    assert context.shutdown_called is True


def test_run_server_prints_startup_failure_to_stderr(tmp_path, capsys):
    class BrokenContext(FakeContext):
        def start(self):
            raise RuntimeError("camera init failed")

    context = BrokenContext()
    code = run_server(
        tmp_path / "config.toml",
        tmp_path / "data",
        context_factory=lambda config, data_path=None: context,
        install_signals=False,
    )

    assert code == 1
    assert context.shutdown_called is True
    captured = capsys.readouterr()
    assert "camera init failed" in captured.err


def test_run_server_redacts_credentials_in_startup_errors(tmp_path, capsys):
    class BrokenContext(FakeContext):
        def start(self):
            raise RuntimeError("cannot open rtsp://operator:s3cret@10.0.0.5/stream")

    code = run_server(
        tmp_path / "config.toml",
        tmp_path / "data",
        context_factory=lambda config, data_path=None: BrokenContext(),
        install_signals=False,
    )

    assert code == 1
    captured = capsys.readouterr()
    assert "s3cret" not in captured.err
    assert "operator" not in captured.err
    assert "rtsp://10.0.0.5/stream" in captured.err
