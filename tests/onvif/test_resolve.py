"""resolve_onvif_source tests with injected fake ONVIF clients (no network)."""

from __future__ import annotations

import pytest

from vigil.onvif import OnvifError, OnvifProfile, resolve_onvif_source
from vigil.onvif import client as client_module


class FakeClient:
    def __init__(self, profiles, uris=None, fail=None):
        self._profiles = profiles
        self._uris = uris or {}
        self._fail = fail
        self.requested_tokens = []

    def profiles(self):
        if self._fail is not None:
            raise self._fail
        return list(self._profiles)

    def stream_uri(self, profile_token):
        self.requested_tokens.append(profile_token)
        if self._fail is not None:
            raise self._fail
        return self._uris[profile_token]


def profile_set():
    return [
        OnvifProfile(token="Profile_Main", name="Main stream"),
        OnvifProfile(token="Profile_Sub", name="Sub stream"),
        OnvifProfile(token="Profile_Third", name="Third stream"),
    ]


def uris():
    return {
        "Profile_Main": "rtsp://10.0.0.5:554/stream1",
        "Profile_Sub": "rtsp://10.0.0.5:554/stream2",
        "Profile_Third": "rtsp://10.0.0.5:554/stream3",
    }


def make_factory(client, calls=None):
    def factory(host, username, password, timeout):
        if calls is not None:
            calls.append((host, username, password, timeout))
        return client

    return factory


def test_resolve_selects_sub_by_default_and_embeds_decoded_credentials():
    calls = []
    fake = FakeClient(profile_set(), uris())
    result = resolve_onvif_source(
        "onvif://operator:p%40ss@10.0.0.5",
        timeout=2.5,
        client_factory=make_factory(fake, calls),
    )
    assert calls == [("10.0.0.5", "operator", "p@ss", 2.5)]
    assert fake.requested_tokens == ["Profile_Sub"]
    assert result == "rtsp://operator:p%40ss@10.0.0.5:554/stream2"


@pytest.mark.parametrize(
    "stream, expected_token",
    [
        ("main", "Profile_Main"),
        ("record", "Profile_Main"),
        ("sub", "Profile_Sub"),
        ("detect", "Profile_Sub"),
        ("live", "Profile_Sub"),
        ("analysis", "Profile_Sub"),
        ("third", "Profile_Third"),
        ("MAIN", "Profile_Main"),
        ("Profile_Third", "Profile_Third"),
        ("profile_sub", "Profile_Sub"),
    ],
)
def test_resolve_stream_selection(stream, expected_token):
    fake = FakeClient(profile_set(), uris())
    result = resolve_onvif_source(
        "onvif://user:pass@10.0.0.5",
        stream=stream,
        client_factory=make_factory(fake),
    )
    assert fake.requested_tokens == [expected_token]
    assert result == "rtsp://user:pass@10.0.0.5:554/%s" % (
        {"Profile_Main": "stream1", "Profile_Sub": "stream2", "Profile_Third": "stream3"}[
            expected_token
        ]
    )


def test_resolve_numeric_profile_fallbacks():
    profiles = [
        OnvifProfile(token="Profile_1", name="Camera"),
        OnvifProfile(token="Profile_2", name="Camera"),
    ]
    available = {
        "Profile_1": "rtsp://10.0.0.5/live/1",
        "Profile_2": "rtsp://10.0.0.5/live/2",
    }
    # Tokens contain 1/2, so they match directly; also verify index fallback
    # for opaque tokens.
    fake = FakeClient(profiles, available)
    assert (
        resolve_onvif_source(
            "onvif://u:p@10.0.0.5", stream="sub", client_factory=make_factory(fake)
        )
        == "rtsp://u:p@10.0.0.5/live/2"
    )

    opaque = [
        OnvifProfile(token="tokenA", name="Day"),
        OnvifProfile(token="tokenB", name="Night"),
    ]
    opaque_uris = {
        "tokenA": "rtsp://10.0.0.5/a",
        "tokenB": "rtsp://10.0.0.5/b",
    }
    fake = FakeClient(opaque, opaque_uris)
    assert (
        resolve_onvif_source(
            "onvif://u:p@10.0.0.5", stream="main", client_factory=make_factory(fake)
        )
        == "rtsp://u:p@10.0.0.5/a"
    )
    fake = FakeClient(opaque, opaque_uris)
    assert (
        resolve_onvif_source(
            "onvif://u:p@10.0.0.5", stream="sub", client_factory=make_factory(fake)
        )
        == "rtsp://u:p@10.0.0.5/b"
    )


def test_resolve_falls_back_to_first_profile_when_only_one():
    fake = FakeClient(
        [OnvifProfile(token="only", name="Camera")],
        {"only": "rtsp://10.0.0.5/live"},
    )
    assert (
        resolve_onvif_source(
            "onvif://u:p@10.0.0.5", stream="sub", client_factory=make_factory(fake)
        )
        == "rtsp://u:p@10.0.0.5/live"
    )


def test_resolve_does_not_overwrite_existing_uri_credentials():
    fake = FakeClient(
        [OnvifProfile(token="Profile_Sub", name="Sub")],
        {"Profile_Sub": "rtsp://camera:old@10.0.0.5:554/stream"},
    )
    result = resolve_onvif_source(
        "onvif://operator:newpass@10.0.0.5",
        stream="sub",
        client_factory=make_factory(fake),
    )
    assert result == "rtsp://camera:old@10.0.0.5:554/stream"


def test_resolve_uses_port_on_default_client(monkeypatch):
    seen = {}

    class RecordingClient:
        def __init__(
            self,
            host,
            username="",
            password="",
            timeout=5.0,
            port=None,
            tls=False,
            endpoint=None,
        ):
            seen.update(
                host=host,
                username=username,
                password=password,
                timeout=timeout,
                port=port,
                tls=tls,
                endpoint=endpoint,
            )

        def profiles(self):
            return [OnvifProfile(token="main", name="Main")]

        def stream_uri(self, token):
            return "rtsp://10.0.0.5/stream"

    monkeypatch.setattr(client_module, "OnvifClient", RecordingClient)
    result = resolve_onvif_source("onvif://user:pass@10.0.0.5:8080", timeout=1.0)
    assert result == "rtsp://user:pass@10.0.0.5/stream"
    assert seen["host"] == "10.0.0.5"
    assert seen["port"] == 8080
    assert seen["timeout"] == 1.0
    assert seen["username"] == "user"
    assert seen["password"] == "pass"

    resolve_onvif_source("onvif://10.0.0.5")
    assert seen["port"] is None
    assert seen["username"] == ""
    assert seen["password"] == ""


def test_resolve_rejects_invalid_sources_without_leaking_password():
    with pytest.raises(OnvifError):
        resolve_onvif_source("rtsp://user:secret@10.0.0.5/stream")
    with pytest.raises(OnvifError):
        resolve_onvif_source("onvif://")
    with pytest.raises(OnvifError):
        resolve_onvif_source("onvif://user:secret@10.0.0.5?profile=main")
    with pytest.raises(OnvifError):
        resolve_onvif_source("onvif://user:secret@10.0.0.5:99999")
    with pytest.raises(OnvifError):
        resolve_onvif_source("onvif://user:secret@10.0.0.5/extra/path")


def test_resolve_error_redacts_password_and_empty_profiles_raise():
    fake = FakeClient([], {}, fail=OnvifError("auth failed with p@ss for p%40ss"))
    with pytest.raises(OnvifError) as excinfo:
        resolve_onvif_source(
            "onvif://operator:p%40ss@10.0.0.5",
            client_factory=make_factory(fake),
        )
    text = str(excinfo.value)
    assert "p@ss" not in text
    assert "p%40ss" not in text
    assert "redacted" in text

    fake = FakeClient([], {})
    with pytest.raises(OnvifError) as excinfo:
        resolve_onvif_source(
            "onvif://operator:topsecret@10.0.0.5",
            client_factory=make_factory(fake),
        )
    assert "no media profiles" in str(excinfo.value).lower()
    assert "topsecret" not in str(excinfo.value)

    def exploding_factory(host, username, password, timeout):
        raise RuntimeError("connection failed for topsecret")

    with pytest.raises(OnvifError) as excinfo:
        resolve_onvif_source(
            "onvif://operator:topsecret@10.0.0.5",
            client_factory=exploding_factory,
        )
    text = str(excinfo.value)
    assert "topsecret" not in text
    assert "redacted" in text
