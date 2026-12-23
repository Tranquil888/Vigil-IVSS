"""Private POSIX filesystem modes for user data, logs, and config.

Windows uses account ACLs rather than POSIX mode bits, so every helper is a
best-effort no-op there. On POSIX, failure to chmod (for example a filesystem
that does not support modes) never breaks the operation.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Union

_POSIX = os.name != "nt"


def tight_chmod(path: Union[str, Path], mode: int = 0o600) -> None:
    if not _POSIX:
        return
    try:
        os.chmod(str(path), int(mode))
    except OSError:
        pass


def private_file(path: Union[str, Path], mode: int = 0o600) -> None:
    tight_chmod(path, mode)


def private_dir(path: Union[str, Path]) -> Path:
    target = Path(path)
    target.mkdir(parents=True, exist_ok=True)
    tight_chmod(target, 0o700)
    return target


def private_stream(stream, mode: int = 0o600) -> None:
    if not _POSIX:
        return
    try:
        os.fchmod(stream.fileno(), int(mode))
    except (AttributeError, OSError, ValueError):
        pass
