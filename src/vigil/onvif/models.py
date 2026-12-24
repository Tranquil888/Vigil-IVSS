"""Public dataclasses for ONVIF discovery results and media profiles."""

from __future__ import annotations

from dataclasses import dataclass
from typing import List
from urllib.parse import urlsplit


@dataclass
class DiscoveredDevice:
    xaddrs: List[str]
    types: str = ""
    scopes: str = ""
    endpoint: str = ""

    @property
    def primary_xaddr(self) -> str:
        return self.xaddrs[0] if self.xaddrs else ""

    @property
    def host(self) -> str:
        for xaddr in self.xaddrs:
            try:
                parsed = urlsplit(xaddr)
            except ValueError:
                continue
            if parsed.hostname:
                return parsed.hostname
        if self.endpoint and "://" in self.endpoint:
            try:
                parsed = urlsplit(self.endpoint)
            except ValueError:
                return ""
            return parsed.hostname or ""
        return ""


@dataclass
class OnvifProfile:
    token: str
    name: str
    encoding: str = ""
    width: int = 0
    height: int = 0
    fps: float = 0.0
