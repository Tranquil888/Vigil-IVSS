"""Media range parsing and safe file streaming helpers."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Iterator, Optional, Tuple

from ..storage.recordings import resolve_under


class RangeError(ValueError):
    pass


def parse_range(header: Optional[str], size: int) -> Optional[Tuple[int, int]]:
    """Parse one HTTP byte range into inclusive (start, end).

    Returns None when no Range header is present. Raises RangeError for
    malformed, multi-part, or unsatisfiable ranges.
    """
    if header is None or not str(header).strip():
        return None
    text = str(header).strip()
    if not text.lower().startswith("bytes="):
        raise RangeError("unsupported range unit")
    spec = text[6:].strip()
    if not spec or "," in spec:
        raise RangeError("multiple or empty ranges are not supported")
    if "-" not in spec:
        raise RangeError("range must contain '-'")
    if int(size) <= 0:
        raise RangeError("file is empty")
    left, right = spec.split("-", 1)
    left = left.strip()
    right = right.strip()
    if left == "":
        if not right.isdigit():
            raise RangeError("invalid suffix range")
        suffix = int(right)
        if suffix <= 0:
            raise RangeError("invalid suffix range")
        start = max(0, int(size) - suffix)
        end = int(size) - 1
        return start, end
    if not left.isdigit():
        raise RangeError("invalid range start")
    start = int(left)
    if start >= int(size):
        raise RangeError("range start is beyond the file")
    if right == "":
        end = int(size) - 1
    else:
        if not right.isdigit():
            raise RangeError("invalid range end")
        end = int(right)
        if end < start:
            raise RangeError("range end is before start")
        end = min(end, int(size) - 1)
    return start, end


def safe_media_path(root: Path, stored: str) -> Optional[Path]:
    return resolve_under(root, stored)


def iter_file_range(
    path: Path, start: int, end: int, chunk_size: int = 64 * 1024
) -> Iterator[bytes]:
    remaining = max(0, int(end) - int(start) + 1)
    if remaining <= 0:
        return
    with Path(path).open("rb") as handle:
        handle.seek(int(start))
        while remaining > 0:
            chunk = handle.read(min(int(chunk_size), remaining))
            if not chunk:
                break
            remaining -= len(chunk)
            yield chunk


_FILENAME_SAFE = re.compile(r"[^A-Za-z0-9._-]+")


def attachment_header(filename: str) -> str:
    safe = _FILENAME_SAFE.sub("_", Path(str(filename)).name).strip("._") or "download"
    return 'attachment; filename="%s"' % safe
