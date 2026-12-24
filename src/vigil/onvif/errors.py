"""Error type shared by the ONVIF client and discovery helpers."""

from __future__ import annotations


class OnvifError(Exception):
    """Raised when an ONVIF request, response parse, or source lookup fails."""
