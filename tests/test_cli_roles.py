import io
import json
import sys
from contextlib import redirect_stderr, redirect_stdout

from tests.support import FakeBackend
from vigil.cli import main
from vigil.core.app_context import AppContext


def run_cli(argv, factory=None):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = main(argv, context_factory=factory)
    return code, out.getvalue(), err.getvalue()


def make_factory():
    return lambda cfg, data_path=None: AppContext(  # noqa: E731
        cfg, data_path=data_path, backend=FakeBackend()
    )


def test_roles_cli_add_list_update_assign_and_delete(tmp_path):
    config = tmp_path / "config.toml"
    config.write_text("", encoding="utf-8")
    data = tmp_path / "data"
    base = ["--config", str(config), "--data-dir", str(data)]
    factory = make_factory()

    code, out, err = run_cli(["roles", "list", "--json"] + base, factory)
    assert code == 0, err
    roles = json.loads(out)
    assert [role["slug"] for role in roles] == [
        "resident",
        "visitor",
        "staff",
        "blocked",
    ]

    code, out, err = run_cli(
        ["roles", "add", "Night Escort", "--alert", "--json"] + base, factory
    )
    assert code == 0, err
    added = json.loads(out)
    assert added == {
        "slug": "night-escort",
        "label": "Night Escort",
        "alert": True,
        "builtin": False,
    }

    code, out, err = run_cli(
        ["roles", "update", "night-escort", "--label", "Escort", "--no-alert", "--json"]
        + base,
        factory,
    )
    assert code == 0, err
    updated = json.loads(out)
    assert updated["label"] == "Escort"
    assert updated["alert"] is False

    code, out, err = run_cli(
        ["people", "add", "Ann", "--role", "night-escort", "--json"] + base,
        factory,
    )
    assert code == 0, err
    person_id = json.loads(out)["id"]

    code, out, err = run_cli(
        ["roles", "delete", "night-escort", "--json"] + base, factory
    )
    assert code == 0, err
    deleted = json.loads(out)
    assert deleted == {"slug": "night-escort", "reassigned": 1}

    code, out, err = run_cli(["people", "list", "--json"] + base, factory)
    assert code == 0, err
    row = json.loads(out)[0]
    assert row["id"] == person_id
    assert row["role"] == "resident"


def test_roles_cli_rejects_invalid_and_builtin_changes(tmp_path):
    config = tmp_path / "config.toml"
    config.write_text("", encoding="utf-8")
    data = tmp_path / "data"
    base = ["--config", str(config), "--data-dir", str(data)]
    factory = make_factory()

    code, out, err = run_cli(["roles", "add", "Escort"] + base, factory)
    assert code == 0, err
    code, out, err = run_cli(["roles", "add", "Escort"] + base, factory)
    assert code == 1
    assert "could not add" in err.lower() or "already" in err.lower()

    code, out, err = run_cli(["roles", "delete", "blocked"] + base, factory)
    assert code == 1
    assert "built-in" in err.lower()

    code, out, err = run_cli(
        ["people", "add", "Bob", "--role", "ghost"] + base, factory
    )
    assert code == 1
    assert "unknown role" in err.lower()


def test_roles_cli_refuses_bad_slug_and_unknown_update(tmp_path):
    config = tmp_path / "config.toml"
    config.write_text("", encoding="utf-8")
    data = tmp_path / "data"
    base = ["--config", str(config), "--data-dir", str(data)]
    factory = make_factory()

    code, out, err = run_cli(
        ["roles", "add", "Escort", "--slug", "bad slug"] + base, factory
    )
    assert code == 1
    assert "role ids" in err.lower()

    code, out, err = run_cli(
        ["roles", "update", "missing", "--label", "Nope"] + base, factory
    )
    assert code == 1
    assert "does not exist" in err.lower()


def test_roles_cli_update_requires_an_option(tmp_path):
    config = tmp_path / "config.toml"
    config.write_text("", encoding="utf-8")
    data = tmp_path / "data"
    base = ["--config", str(config), "--data-dir", str(data)]
    code, out, err = run_cli(["roles", "update", "resident"] + base, make_factory())
    assert code == 2
    assert "specify" in err.lower()
