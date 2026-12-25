"""Web session helpers: cookies, bearer extraction and login throttling."""

from __future__ import annotations

import threading
import time
from http.cookies import SimpleCookie
from typing import Callable, Dict, Optional, Tuple


def parse_cookies(header: Optional[str]) -> Dict[str, str]:
    jar = SimpleCookie()
    if header:
        try:
            jar.load(header)
        except Exception:
            return {}
    return {key: morsel.value for key, morsel in jar.items()}


def extract_bearer(header: Optional[str]) -> Optional[str]:
    if not header:
        return None
    parts = str(header).strip().split(None, 1)
    if len(parts) != 2 or parts[0].lower() != "bearer":
        return None
    token = parts[1].strip()
    return token or None


def session_cookie_header(
    token: str, *, max_age: int, secure: bool = False
) -> str:
    parts = [
        "vigil_session=%s" % token,
        "Path=/",
        "HttpOnly",
        "SameSite=Lax",
        "Max-Age=%d" % max(0, int(max_age)),
    ]
    if secure:
        parts.append("Secure")
    return "; ".join(parts)


def clear_session_cookie_header(*, secure: bool = False) -> str:
    parts = [
        "vigil_session=",
        "Path=/",
        "HttpOnly",
        "SameSite=Lax",
        "Max-Age=0",
    ]
    if secure:
        parts.append("Secure")
    return "; ".join(parts)


def csrf_cookie_header(token: str, *, secure: bool = False) -> str:
    parts = [
        "vigil_csrf=%s" % token,
        "Path=/",
        "SameSite=Lax",
        "Max-Age=3600",
    ]
    if secure:
        parts.append("Secure")
    return "; ".join(parts)


class LoginLimiter:
    def __init__(
        self,
        threshold: int = 5,
        lockout_seconds: float = 300.0,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.threshold = max(1, int(threshold))
        self.lockout_seconds = max(0.0, float(lockout_seconds))
        self._clock = clock
        self._lock = threading.Lock()
        self._failures: Dict[str, int] = {}
        self._last_failure: Dict[str, float] = {}
        self._locked_until: Dict[str, float] = {}

    def _prune(self, now: float) -> None:
        if len(self._failures) + len(self._locked_until) < 1024:
            return
        self._locked_until = {
            key: value for key, value in self._locked_until.items() if value > now
        }
        window = max(1.0, self.lockout_seconds)
        stale = [
            key
            for key, stamp in self._last_failure.items()
            if now - stamp > window and key not in self._locked_until
        ]
        for key in stale:
            self._failures.pop(key, None)
            self._last_failure.pop(key, None)
        if len(self._failures) > 100000:
            oldest = sorted(self._last_failure, key=self._last_failure.get)[:10000]
            for key in oldest:
                self._failures.pop(key, None)
                self._last_failure.pop(key, None)
                self._locked_until.pop(key, None)

    def allowed(self, key: str) -> Tuple[bool, int]:
        now = float(self._clock())
        with self._lock:
            self._prune(now)
            until = self._locked_until.get(key)
            if until is not None and until > now:
                return False, max(1, int(until - now))
            if until is not None and until <= now:
                self._locked_until.pop(key, None)
                self._failures.pop(key, None)
                self._last_failure.pop(key, None)
            return True, 0

    def failure(self, key: str) -> int:
        now = float(self._clock())
        with self._lock:
            self._prune(now)
            count = self._failures.get(key, 0) + 1
            self._failures[key] = count
            self._last_failure[key] = now
            if count >= self.threshold:
                self._locked_until[key] = now + self.lockout_seconds
            return count

    def success(self, key: str) -> None:
        with self._lock:
            self._failures.pop(key, None)
            self._last_failure.pop(key, None)
            self._locked_until.pop(key, None)
