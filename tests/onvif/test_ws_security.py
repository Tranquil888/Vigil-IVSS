"""WS-Security UsernameToken for ONVIF devices that require it."""

from __future__ import annotations

import base64
import hashlib
import io
import xml.etree.ElementTree as ET

import pytest

from tests.onvif import fixtures
from vigil.onvif.client import OnvifClient
from vigil.onvif.errors import OnvifError
from vigil.onvif.soap import inject_wsse_header, wsse_username_token_header


def test_wsse_header_escapes_credentials_and_parses():
    header = wsse_username_token_header(
        'user&<"',
        'p<a&ss>"',
        nonce=b"0123456789abcdef",
        created="2026-12-25T12:00:00Z",
    )
    assert "PasswordText" in header
    assert "wsse:Security" in header
    assert "&amp;" in header and "&lt;" in header
    assert 'p<a&ss>"' not in header
    envelope = inject_wsse_header(
        fixtures.ENVELOPE_OPEN + "<tds:GetDeviceInformation/></s:Body></s:Envelope>",
        'user&<"',
        'p<a&ss>"',
        nonce=b"0123456789abcdef",
        created="2026-12-25T12:00:00Z",
    )
    root = ET.fromstring(envelope)
    texts = [element.text for element in root.iter()]
    assert 'user&<"' in texts
    assert 'p<a&ss>"' in texts


def test_wsse_password_digest_matches_rfc_spec():
    nonce = b"nonce-bytes"
    created = "2026-12-25T12:00:00Z"
    header = wsse_username_token_header(
        "admin", "secret", nonce=nonce, created=created, digest=True
    )
    expected = base64.b64encode(
        hashlib.sha1(nonce + created.encode() + b"secret").digest()
    ).decode()
    assert expected in header
    assert "PasswordDigest" in header


def test_wsse_client_sends_security_header_and_requires_credentials():
    captured = {}

    class Response:
        def read(self, *args):
            return fixtures.DEVICE_INFO_XML.encode("utf-8")

        def close(self):
            pass

    class Opener:
        def open(self, request, timeout=None):
            captured["url"] = request.full_url
            captured["body"] = request.data
            return Response()

    client = OnvifClient(
        "192.168.1.50",
        "admin",
        "s3cret&<",
        auth_mode="wsse",
    )
    client._opener = Opener()
    info = client.device_information()
    assert info["manufacturer"] == "Acme Cameras"
    body = captured["body"].decode("utf-8")
    assert "<wsse:Security" in body
    assert "<wsse:Username>admin</wsse:Username>" in body
    assert "s3cret&amp;&lt;" in body
    assert "s3cret&<" not in body

    missing = OnvifClient("192.168.1.50", "", "", auth_mode="wsse")
    with pytest.raises(OnvifError, match="requires a username"):
        missing.device_information()
