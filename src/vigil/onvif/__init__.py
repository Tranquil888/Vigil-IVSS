"""Stdlib-only ONVIF WS-Discovery, SOAP client, and source resolver."""

from __future__ import annotations

from .client import (
    OnvifClient,
    parse_device_information,
    parse_presets,
    parse_profiles,
    parse_services,
    parse_stream_uri,
    resolve_onvif_source,
)
from .discovery import discover, parse_probe_matches
from .errors import OnvifError
from .models import DiscoveredDevice, OnvifProfile

__all__ = [
    "DiscoveredDevice",
    "OnvifClient",
    "OnvifError",
    "OnvifProfile",
    "discover",
    "parse_device_information",
    "parse_presets",
    "parse_probe_matches",
    "parse_profiles",
    "parse_services",
    "parse_stream_uri",
    "resolve_onvif_source",
]
