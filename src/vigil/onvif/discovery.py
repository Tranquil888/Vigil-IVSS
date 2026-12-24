"""Minimal WS-Discovery probe and ProbeMatches parser (stdlib only)."""

from __future__ import annotations

import socket
import time
import uuid
import xml.etree.ElementTree as ET
from typing import Callable, List, Optional

from .models import DiscoveredDevice

WS_DISCOVERY_ADDRESS = "239.255.255.250"
WS_DISCOVERY_PORT = 3702


def _local_name(tag) -> str:
    if not isinstance(tag, str):
        return ""
    return tag.rsplit("}", 1)[-1]


def _iter_local(root, name: str):
    for element in root.iter():
        if _local_name(element.tag) == name:
            yield element


def _find_first(root, name: str):
    for element in root.iter():
        if _local_name(element.tag) == name:
            return element
    return None


def _direct_children(element, name: str) -> List[ET.Element]:
    return [child for child in list(element) if _local_name(child.tag) == name]


def _clean_text(element) -> str:
    if element is None or element.text is None:
        return ""
    return " ".join(element.text.split())


def parse_probe_matches(data: bytes) -> List[DiscoveredDevice]:
    """Parse a WS-Discovery ProbeMatches datagram into devices.

    Malformed or unrelated payloads parse to an empty list.
    """
    if data is None:
        return []
    if isinstance(data, str):
        raw = data.encode("utf-8")
    else:
        try:
            raw = bytes(data)
        except (TypeError, ValueError):
            return []
    try:
        root = ET.fromstring(raw)
    except (ET.ParseError, ValueError, TypeError):
        return []

    devices = []  # type: List[DiscoveredDevice]
    for match in _iter_local(root, "ProbeMatch"):
        endpoint = ""
        for reference in _iter_local(match, "EndpointReference"):
            for address in _direct_children(reference, "Address"):
                endpoint = _clean_text(address)
                if endpoint:
                    break
            if endpoint:
                break
        if not endpoint:
            endpoint = _clean_text(_find_first(match, "Address"))
        types = _clean_text(_find_first(match, "Types"))
        scopes = _clean_text(_find_first(match, "Scopes"))
        xaddrs_text = _clean_text(_find_first(match, "XAddrs"))
        xaddrs = xaddrs_text.split() if xaddrs_text else []
        if not (endpoint or types or scopes or xaddrs):
            continue
        devices.append(
            DiscoveredDevice(
                xaddrs=xaddrs,
                types=types,
                scopes=scopes,
                endpoint=endpoint,
            )
        )
    return devices


def _build_probe() -> bytes:
    message_id = "urn:uuid:%s" % uuid.uuid4()
    body = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope" '
        'xmlns:a="http://schemas.xmlsoap.org/ws/2004/08/addressing" '
        'xmlns:d="http://schemas.xmlsoap.org/ws/2005/04/discovery" '
        'xmlns:dn="http://www.onvif.org/ver10/network/wsdl">'
        "<s:Header>"
        "<a:Action>http://schemas.xmlsoap.org/ws/2005/04/discovery/Probe</a:Action>"
        "<a:MessageID>%s</a:MessageID>"
        "<a:To>urn:schemas-xmlsoap-org:ws:2005:04:discovery</a:To>"
        "</s:Header>"
        "<s:Body><d:Probe><d:Types>dn:NetworkVideoTransmitter</d:Types>"
        "</d:Probe></s:Body>"
        "</s:Envelope>"
        % message_id
    )
    return body.encode("utf-8")


def discover(
    timeout: float = 2.0,
    interface: Optional[str] = None,
    sock_factory: Optional[Callable[[], socket.socket]] = None,
) -> List[DiscoveredDevice]:
    """Send a WS-Discovery probe and collect matching ONVIF devices.

    Never raises: socket and factory failures simply yield an empty list.
    """
    devices = []  # type: List[DiscoveredDevice]
    seen = set()
    sock = None
    try:
        try:
            duration = max(0.0, float(timeout))
        except (TypeError, ValueError):
            duration = 2.0
        deadline = time.monotonic() + duration
        if sock_factory is not None:
            sock = sock_factory()
        else:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
        try:
            sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 1)
        except (OSError, AttributeError):
            pass
        if interface:
            try:
                sock.setsockopt(
                    socket.IPPROTO_IP,
                    socket.IP_MULTICAST_IF,
                    socket.inet_aton(str(interface)),
                )
            except (OSError, ValueError, AttributeError):
                pass
        try:
            sock.sendto(_build_probe(), (WS_DISCOVERY_ADDRESS, WS_DISCOVERY_PORT))
        except (OSError, AttributeError, ValueError):
            return devices
        attempted = False
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0 and attempted:
                break
            attempted = True
            try:
                sock.settimeout(max(0.01, remaining))
            except (OSError, AttributeError):
                pass
            try:
                if hasattr(sock, "recvfrom"):
                    data, _address = sock.recvfrom(65535)
                else:
                    data = sock.recv(65535)
            except (socket.timeout, TimeoutError):
                break
            except OSError:
                break
            if not data:
                break
            if isinstance(data, str):
                data = data.encode("utf-8")
            for device in parse_probe_matches(data):
                key = device.endpoint or (
                    tuple(device.xaddrs),
                    device.types,
                    device.scopes,
                )
                if key in seen:
                    continue
                seen.add(key)
                devices.append(device)
    except Exception:
        return devices
    finally:
        if sock is not None:
            try:
                sock.close()
            except Exception:
                pass
    return devices
