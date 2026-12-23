import io
import json
import sys
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

import cv2
import numpy as np

from tests.support import FakeBackend
from vigil.cli import main
from vigil.core.app_context import AppContext


def run_cli(argv, factory=None, stdin_text=None):
    out, err = io.StringIO(), io.StringIO()
    old = sys.stdin
    if stdin_text is not None:
        sys.stdin = io.StringIO(stdin_text)
    try:
        with redirect_stdout(out), redirect_stderr(err):
            code = main(argv, context_factory=factory)
    finally:
        sys.stdin = old
    return code, out.getvalue(), err.getvalue()


def make_image(path):
    image = np.full((180, 180, 3), 100, dtype=np.uint8)
    cv2.imwrite(str(path), image)
    return path


def test_people_add_list_update_delete_round_trip(tmp_path):
    config = tmp_path / "config.toml"
    config.write_text("", encoding="utf-8")
    data = tmp_path / "data"
    photo = make_image(tmp_path / "ann.jpg")
    factory = lambda cfg, data_path=None: AppContext(  # noqa: E731
        cfg, data_path=data_path, backend=FakeBackend()
    )

    code, out, err = run_cli(
        [
            "people",
            "add",
            "Ann",
            "--alias",
            "Annie",
            "--role",
            "visitor",
            "--watchlist",
            "--no-notify",
            "--threshold",
            "0.22",
            "--photo",
            str(photo),
            "--config",
            str(config),
            "--data-dir",
            str(data),
            "--json",
        ],
        factory,
    )
    assert code == 0, err
    added = json.loads(out)
    person_id = added["id"]
    assert added["errors"] == []
    assert added["photos"][0]["ok"] is True

    code, out, err = run_cli(
        [
            "people",
            "list",
            "--config",
            str(config),
            "--data-dir",
            str(data),
            "--json",
        ],
        factory,
    )
    assert code == 0
    rows = json.loads(out)
    assert rows[0]["name"] == "Ann"
    assert rows[0]["alias"] == "Annie"
    assert rows[0]["role"] == "visitor"
    assert rows[0]["watchlist"] == 1
    assert rows[0]["notify_enabled"] == 0
    assert rows[0]["threshold_override"] == 0.22

    code, out, err = run_cli(
        [
            "people",
            "update",
            str(person_id),
            "--name",
            "Ann B",
            "--enable",
            "--notify",
            "--clear-threshold",
            "--role",
            "resident",
            "--config",
            str(config),
            "--data-dir",
            str(data),
            "--json",
        ],
        factory,
    )
    assert code == 0, err
    code, out, err = run_cli(
        [
            "people",
            "list",
            "--config",
            str(config),
            "--data-dir",
            str(data),
            "--json",
        ],
        factory,
    )
    row = json.loads(out)[0]
    assert row["name"] == "Ann B"
    assert row["role"] == "resident"
    assert row["threshold_override"] is None
    assert row["notify_enabled"] == 1
    assert row["enabled"] == 1

    code, out, err = run_cli(
        [
            "people",
            "delete",
            str(person_id),
            "--yes",
            "--config",
            str(config),
            "--data-dir",
            str(data),
        ],
        factory,
    )
    assert code == 0, err
    code, out, err = run_cli(
        [
            "people",
            "list",
            "--config",
            str(config),
            "--data-dir",
            str(data),
            "--json",
        ],
        factory,
    )
    assert json.loads(out) == []
    assert list((data / "people").glob("*")) == []


def test_people_delete_requires_yes(tmp_path):
    config = tmp_path / "config.toml"
    config.write_text("", encoding="utf-8")
    data = tmp_path / "data"
    factory = lambda cfg, data_path=None: AppContext(  # noqa: E731
        cfg, data_path=data_path, backend=FakeBackend()
    )
    run_cli(
        [
            "people",
            "add",
            "Ann",
            "--config",
            str(config),
            "--data-dir",
            str(data),
        ],
        factory,
    )
    code, out, err = run_cli(
        [
            "people",
            "delete",
            "1",
            "--config",
            str(config),
            "--data-dir",
            str(data),
        ],
        factory,
    )
    assert code == 2
    assert "--yes" in err
    code, out, err = run_cli(
        [
            "people",
            "list",
            "--config",
            str(config),
            "--data-dir",
            str(data),
            "--json",
        ],
        factory,
    )
    assert len(json.loads(out)) == 1


def test_people_add_imports_photo_without_models_and_rebuild_reports_reason(tmp_path):
    config = tmp_path / "config.toml"
    config.write_text("", encoding="utf-8")
    data = tmp_path / "data"
    photo = make_image(tmp_path / "p.jpg")
    backend = FakeBackend()
    backend.can_embed = False
    factory = lambda cfg, data_path=None: AppContext(  # noqa: E731
        cfg, data_path=data_path, backend=backend
    )
    code, out, err = run_cli(
        [
            "people",
            "add",
            "Ann",
            "--photo",
            str(photo),
            "--config",
            str(config),
            "--data-dir",
            str(data),
        ],
        factory,
    )
    assert code == 0, err
    assert (data / "people").exists()
    assert list((data / "people").glob("person-*"))
    code, out, err = run_cli(
        [
            "people",
            "rebuild",
            "--config",
            str(config),
            "--data-dir",
            str(data),
            "--json",
        ],
        factory,
    )
    assert code == 1
    assert "recognition model is not available" in err.lower()
