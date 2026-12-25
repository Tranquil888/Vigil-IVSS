"""Cross-platform hidden/masked secret prompt used by setup."""

from __future__ import annotations

import io

import pytest

from vigil.prompts import read_secret


def test_masked_prompt_shows_stars_and_handles_backspace():
    out = io.StringIO()
    keys = iter(["a", "b", "\x08", "c", "\r"])
    value = read_secret("Admin password: ", getch=lambda: next(keys), writer=out)
    assert value == "ac"
    rendered = out.getvalue()
    assert rendered.startswith("Admin password: ")
    assert "*" in rendered
    assert "\x08 \x08" in rendered


def test_secret_prompt_falls_back_to_visible_line_when_not_a_tty():
    out = io.StringIO()
    stream = io.StringIO("s3cret\n")
    value = read_secret(
        "Password: ", stream=stream, writer=out, is_tty=False
    )
    assert value == "s3cret"
    assert out.getvalue().startswith("Password: ")


def test_secret_prompt_raises_on_closed_input():
    out = io.StringIO()
    with pytest.raises(EOFError):
        read_secret(
            "Password: ",
            stream=io.StringIO(""),
            writer=out,
            is_tty=False,
        )
