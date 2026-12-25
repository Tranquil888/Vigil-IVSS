"""Terminal helpers that make password entry visible and reliable.

``getpass`` hides everything on Windows, which looks like the keyboard is not
working. The Windows console path here uses ``msvcrt.getwch`` directly and
echoes one ``*`` per character. POSIX still uses ``getpass``; piped/redirected
stdin falls back to a visible line read so non-interactive setups can provide
the password without depending on a controlling terminal.
"""

from __future__ import annotations

import getpass
import io
import os
import sys
from typing import Callable, Optional, TextIO


def _read_masked(
    prompt: str,
    getch: Callable[[], str],
    writer: TextIO,
) -> str:
    writer.write(prompt)
    writer.flush()
    chars = []
    while True:
        try:
            char = str(getch())
        except EOFError:
            writer.write("\n")
            writer.flush()
            raise
        if char in ("\r", "\n"):
            writer.write("\n")
            writer.flush()
            break
        if char in ("\x08", "\x7f"):
            if chars:
                chars.pop()
                writer.write("\b \b")
                writer.flush()
            continue
        if char == "\x03":
            writer.write("\n")
            writer.flush()
            raise KeyboardInterrupt
        if char in ("\x00", "\xe0"):
            # Windows function/arrow keys send a two-character sequence.
            try:
                getch()
            except Exception:
                pass
            continue
        if char < " ":
            continue
        chars.append(char)
        writer.write("*")
        writer.flush()
    return "".join(chars)


def read_secret(
    prompt: str,
    *,
    stream: Optional[TextIO] = None,
    writer: Optional[TextIO] = None,
    getch: Optional[Callable[[], str]] = None,
    is_tty: Optional[bool] = None,
) -> str:
    """Read a password, showing ``*`` on Windows consoles.

    Raises ``EOFError`` when input is closed and ``KeyboardInterrupt`` when the
    user presses Ctrl+C.
    """
    input_stream = stream if stream is not None else sys.stdin
    output = writer if writer is not None else sys.stdout
    if getch is not None:
        return _read_masked(prompt, getch, output)
    if is_tty is None:
        try:
            is_tty = bool(input_stream is not None and input_stream.isatty())
        except Exception:
            is_tty = False
    if not is_tty or input_stream is None:
        output.write(prompt)
        output.flush()
        if input_stream is None:
            raise EOFError("password input is not available")
        line = input_stream.readline()
        if line == "":
            raise EOFError("password input was closed")
        output.write("\n")
        output.flush()
        return line.rstrip("\r\n")
    if os.name == "nt" and sys.platform == "win32":
        import msvcrt

        return _read_masked(prompt, msvcrt.getwch, output)
    return getpass.getpass(prompt, stream=output)
