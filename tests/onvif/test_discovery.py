"""ONVIF WS-Discovery tests using an injected socket (no network)."""

from __future__ import annotations

import socket

from vigil.onvif import DiscoveredDevice, discover
from vigil.onvif.discovery import parse_probe_matches

from .fixtures import EMPTY_PROBE_MATCHES_XML, PROBE_MATCHES_XML


class FakeSocket:
    def __init__(self, responses=(), send_error=None):
        self.responses = list(responses)
        self.send_error = send_error
        self.sent = []
        self.options = []
        self.timeouts = []
        self.closed = False

    def setsockopt(self, *args):
        self.options.append(args)

    def settimeout(self, value):
        self.timeouts.append(value)

    def sendto(self, data, target):
        if self.send_error is not None:
            raise self.send_error
        self.sent.append((data, target))
        return len(data)

    def recvfrom(self, size):
        if not self.responses:
            raise socket.timeout("timed out")
        return self.responses.pop(0), ("10.0.0.5", 3702)

    def close(self):
        self.closed = True


def test_parse_probe_matches_maps_devices_and_xaddrs():
    devices = parse_probe_matches(PROBE_MATCHES_XML.encode("utf-8"))
    assert len(devices) == 2
    assert isinstance(devices[0], DiscoveredDevice)
    first = devices[0]
    assert first.endpoint == "urn:uuid:11111111-2222-3333-4444-555555555555"
    assert first.types == "dn:NetworkVideoTransmitter"
    assert (
        first.scopes
        == "onvif://www.onvif.org/type/video_encoder onvif://www.onvif.org/name/Acme"
    )
    assert first.xaddrs == [
        "http://10.0.0.5/onvif/device_service",
        "http://[fe80::1]/onvif/device_service",
    ]
    assert first.host == "10.0.0.5"
    second = devices[1]
    assert second.endpoint == "urn:uuid:aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
    assert second.types == "dn:NetworkVideoTransmitter tds:Device"
    assert second.scopes == "onvif://www.onvif.org/name/Gate"
    assert second.xaddrs == ["http://192.168.1.50:8080/onvif/device_service"]
    assert second.host == "192.168.1.50"


def test_parse_probe_matches_handles_empty_and_malformed_payloads():
    assert parse_probe_matches(EMPTY_PROBE_MATCHES_XML.encode("utf-8")) == []
    assert parse_probe_matches(b"not xml at all") == []
    assert parse_probe_matches(b"") == []


def test_discover_sends_probe_and_collects_unique_devices():
    payload = PROBE_MATCHES_XML.encode("utf-8")
    fake = FakeSocket(responses=[payload, payload])
    devices = discover(timeout=0.5, interface="127.0.0.1", sock_factory=lambda: fake)

    assert len(fake.sent) == 1
    request, target = fake.sent[0]
    assert target == ("239.255.255.250", 3702)
    assert b"Probe" in request
    assert b"NetworkVideoTransmitter" in request
    # Duplicate ProbeMatch responses are de-duplicated by endpoint.
    assert [device.endpoint for device in devices] == [
        "urn:uuid:11111111-2222-3333-4444-555555555555",
        "urn:uuid:aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee",
    ]
    assert fake.closed is True
    # The interface was applied as a multicast interface option.
    assert any(option[1] == socket.IP_MULTICAST_IF for option in fake.options)


def test_discover_returns_empty_on_socket_and_factory_errors():
    failing = FakeSocket(send_error=OSError("network unreachable"))
    assert (
        discover(timeout=0.2, sock_factory=lambda: failing) == []
    )
    assert failing.closed is True

    def broken_factory():
        raise RuntimeError("cannot create socket")

    assert discover(timeout=0.2, sock_factory=broken_factory) == []


def test_discover_returns_empty_when_socket_times_out_without_matches():
    fake = FakeSocket(responses=[])
    assert discover(timeout=0.1, sock_factory=lambda: fake) == []
    assert fake.closed is True
