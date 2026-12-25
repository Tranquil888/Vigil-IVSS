"""Remove anything secret before a line reaches the developer log."""

from __future__ import annotations

import re

REDACTED = "[redacted]"
EMBEDDING_OMITTED = "[embedding omitted]"

_CREDENTIALS_IN_URL = re.compile(
    r"(?i)\b([a-z][a-z0-9+.-]*)://[^\s/?#]*@"
)
_AUTH = re.compile(
    r"(?i)\b((?:proxy-)?authorization\s*[:=]\s*)"
    r"(?:(?:basic|bearer|digest|token|negotiate)\s+)?"
    r"[^\s,;]+(?:\s*,\s*[^,;\r\n]+)*"
)
_QUERY_SECRET = re.compile(
    r"(?i)([?&][^=&\s\"']*(?:pass|pwd|token|secret|key|auth|login|user|account|session|credential|signature)[^=&\s\"']*=)"
    r"[^&\s\"']+"
)
_ASSIGNMENT = re.compile(
    r"(?i)\b(password|passwd|pwd|token|secret|api[_-]?key)\b\s*[=:]\s*[^\s&,;]+"
)
_JSON_ASSIGNMENT = re.compile(
    r'(?i)("(?:password|passwd|pwd|token|secret|api[_-]?key)"\s*:\s*)"[^"]*"'
)
_VECTOR = re.compile(
    r"\[\s*(?:-?\d+(?:\.\d+)?\s*,\s*){16,}-?\d+(?:\.\d+)?\s*\]"
)


def redact_text(text: str) -> str:
    text = _VECTOR.sub(EMBEDDING_OMITTED, text)
    text = _CREDENTIALS_IN_URL.sub(lambda match: match.group(1) + "://", text)
    text = _AUTH.sub(lambda match: match.group(1) + REDACTED, text)
    text = _QUERY_SECRET.sub(lambda match: match.group(1) + REDACTED, text)
    text = _JSON_ASSIGNMENT.sub(lambda match: match.group(1) + '"' + REDACTED + '"', text)
    text = _ASSIGNMENT.sub(lambda match: match.group(1) + "=" + REDACTED, text)
    return text
