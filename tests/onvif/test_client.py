"""ONVIF SOAP client tests driven by recorded fixtures (no network)."""

from __future__ import annotations

import io
from urllib.error import HTTPError

import pytest

from vigil.onvif import OnvifClient, OnvifError, OnvifProfile
from vigil.onvif.client import (
    parse_device_information,
    parse_presets,
    parse_profiles,
    parse_services,
    parse_stream_uri,
)

from .fixtures import (
    DEVICE_INFO_XML,
    DEVICE_NS,
    EMPTY_STREAM_URI_XML,
    ENCODER_CONFIGS_XML,
    FAULT_XML,
    MEDIA_NS,
    PRESETS_XML,
    PROFILES_XML,
    PTZ_NS,
    PTZ_OK_XML,
    SERVICES_XML,
    STREAM_URI_XML,
)


class FakeResponse:
    def __init__(self, data):
        self.data = data

    def read(self):
        return self.data

    def close(self):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class FakeOpener:
    def __init__(self, responder):
        self.responder = responder
        self.requests = []

    def open(self, request, timeout=None):
        body = request.data
        if isinstance(body, bytes):
            body = body.decode("utf-8")
        self.requests.append((request.full_url, body, timeout))
        result = self.responder(request.full_url, body)
        if isinstance(result, str):
            result = result.encode("utf-8")
        if isinstance(result, bytes):
            return FakeResponse(result)
        raise result


def default_responder(url, body):
    if "GetServices" in body:
        return SERVICES_XML
    if "GetVideoEncoderConfigurations" in body:
        return ENCODER_CONFIGS_XML
    if "GetProfiles" in body:
        return PROFILES_XML
    if "GetDeviceInformation" in body:
        return DEVICE_INFO_XML
    if "GetStreamUri" in body:
        return STREAM_URI_XML
    if "GetPresets" in body:
        return PRESETS_XML
    if "ContinuousMove" in body:
        return PTZ_OK_XML
    if "AbsoluteMove" in body:
        return PTZ_OK_XML
    if "Stop" in body:
        return PTZ_OK_XML
    raise AssertionError("unexpected SOAP request: %s" % body)


def make_client(responder=default_responder, **kwargs):
    client = OnvifClient("10.0.0.5", "admin", "s3cret", **kwargs)
    opener = FakeOpener(responder)
    client._opener = opener
    return client, opener


def test_parse_device_information_helper():
    info = parse_device_information(DEVICE_INFO_XML)
    assert info == {
        "manufacturer": "Acme Cameras",
        "model": "AC-1000",
        "firmwareVersion": "1.2.3",
        "serialNumber": "SN-42",
        "hardwareId": "HW-7",
    }


def test_device_information_posts_to_device_service():
    client, opener = make_client()
    info = client.device_information()
    assert info["manufacturer"] == "Acme Cameras"
    assert info["model"] == "AC-1000"
    url, body, timeout = opener.requests[0]
    assert url == "http://10.0.0.5/onvif/device_service"
    assert "GetDeviceInformation" in body
    assert timeout == 5.0
    # Credentials never appear in repr or request bodies.
    assert "s3cret" not in repr(client)
    assert "s3cret" not in body


def test_parse_profiles_and_enrichment():
    assert parse_profiles(PROFILES_XML) == [
        OnvifProfile(token="Profile_1", name="Main"),
        OnvifProfile(token="Profile_2", name="Sub"),
        OnvifProfile(token="Profile_3", name="Third"),
    ]
    client, opener = make_client()
    profiles = client.profiles()
    assert profiles == [
        OnvifProfile(
            token="Profile_1",
            name="Main",
            encoding="H264",
            width=1920,
            height=1080,
            fps=25.0,
        ),
        OnvifProfile(
            token="Profile_2",
            name="Sub",
            encoding="H264",
            width=640,
            height=480,
            fps=15.0,
        ),
        OnvifProfile(
            token="Profile_3",
            name="Third",
            encoding="H265",
            width=1280,
            height=720,
            fps=10.0,
        ),
    ]
    # Requests used the media service advertised by GetServices.
    media_requests = [
        (url, body)
        for url, body, _ in opener.requests
        if "GetProfiles" in body or "GetVideoEncoderConfigurations" in body
    ]
    assert len(media_requests) == 2
    assert all(url == "http://10.0.0.5/onvif/media_service" for url, _ in media_requests)


def test_profiles_still_returns_base_profiles_if_encoder_configs_unsupported():
    def responder(url, body):
        if "GetVideoEncoderConfigurations" in body:
            return FAULT_XML
        return default_responder(url, body)

    client, _ = make_client(responder)
    profiles = client.profiles()
    assert [profile.token for profile in profiles] == [
        "Profile_1",
        "Profile_2",
        "Profile_3",
    ]
    assert profiles[0].encoding == ""


def test_profiles_raises_on_malformed_encoder_config_answer():
    def responder(url, body):
        if "GetVideoEncoderConfigurations" in body:
            return "<broken"
        return default_responder(url, body)

    client, _ = make_client(responder)
    with pytest.raises(OnvifError):
        client.profiles()


def test_stream_uri_and_empty_uri_error():
    assert (
        parse_stream_uri(STREAM_URI_XML)
        == "rtsp://10.0.0.5:554/Streaming/Channels/101"
    )
    client, opener = make_client()
    uri = client.stream_uri("Profile_2")
    assert uri == "rtsp://10.0.0.5:554/Streaming/Channels/101"
    request = [item for item in opener.requests if "GetStreamUri" in item[1]][-1]
    assert request[0] == "http://10.0.0.5/onvif/media_service"
    assert "<trt:ProfileToken>Profile_2</trt:ProfileToken>" in request[1]
    assert "RTP-Unicast" in request[1]
    assert "RTSP" in request[1]

    def empty_uri(url, body):
        if "GetStreamUri" in body:
            return EMPTY_STREAM_URI_XML
        return default_responder(url, body)

    client, _ = make_client(empty_uri)
    with pytest.raises(OnvifError) as excinfo:
        client.stream_uri("Profile_1")
    assert "empty" in str(excinfo.value).lower()


def test_services_maps_namespaces_and_falls_back_to_device_url():
    assert parse_services(SERVICES_XML) == {
        DEVICE_NS: "http://10.0.0.5/onvif/device_service",
        MEDIA_NS: "http://10.0.0.5/onvif/media_service",
        PTZ_NS: "http://10.0.0.5/onvif/ptz_service",
    }
    client, _ = make_client()
    assert client.services()[PTZ_NS] == "http://10.0.0.5/onvif/ptz_service"
    # Cached: a second call does not hit the device again.
    client.services()

    def failing(url, body):
        if "GetServices" in body:
            return HTTPError(url, 500, "Server Error", {}, io.BytesIO(b""))
        return default_responder(url, body)

    fallback_client, _ = make_client(failing)
    assert fallback_client.services() == {
        DEVICE_NS: "http://10.0.0.5/onvif/device_service"
    }


def test_ptz_continuous_stop_absolute_and_presets():
    client, opener = make_client()

    client.continuous_move("Profile_1", pan=0.25, tilt=-0.5, zoom=0.1)
    body = [item[1] for item in opener.requests if "ContinuousMove" in item[1]][-1]
    url = [item[0] for item in opener.requests if "ContinuousMove" in item[1]][-1]
    assert url == "http://10.0.0.5/onvif/ptz_service"
    assert "<tptz:ProfileToken>Profile_1</tptz:ProfileToken>" in body
    assert 'x="0.25"' in body
    assert 'y="-0.5"' in body
    assert 'x="0.1"' in body

    client.stop_ptz("Profile_1")
    stop_body = [item[1] for item in opener.requests if "Stop" in item[1]][-1]
    assert "<tptz:ProfileToken>Profile_1</tptz:ProfileToken>" in stop_body
    assert "<tptz:PanTilt>true</tptz:PanTilt>" in stop_body
    assert "<tptz:Zoom>true</tptz:Zoom>" in stop_body

    client.stop_ptz("Profile_1", pan_tilt=False, zoom=True)
    stop_body = [item[1] for item in opener.requests if "Stop" in item[1]][-1]
    assert "<tptz:PanTilt>false</tptz:PanTilt>" in stop_body
    assert "<tptz:Zoom>true</tptz:Zoom>" in stop_body

    client.absolute_move("Profile_1", pan=0.1, tilt=0.2, zoom=0.3)
    abs_body = [item[1] for item in opener.requests if "AbsoluteMove" in item[1]][-1]
    assert "<tptz:ProfileToken>Profile_1</tptz:ProfileToken>" in abs_body
    assert "<tptz:Position>" in abs_body
    assert 'x="0.1"' in abs_body
    assert 'y="0.2"' in abs_body
    assert 'x="0.3"' in abs_body

    assert parse_presets(PRESETS_XML) == [
        {"token": "Preset_1", "name": "Home"},
        {"token": "Preset_2", "name": "Gate"},
    ]
    assert client.presets("Profile_1") == [
        {"token": "Preset_1", "name": "Home"},
        {"token": "Preset_2", "name": "Gate"},
    ]
    presets_body = [item[1] for item in opener.requests if "GetPresets" in item[1]][-1]
    assert "<tptz:ProfileToken>Profile_1</tptz:ProfileToken>" in presets_body


def test_ptz_rejects_non_numeric_values():
    client, _ = make_client()
    with pytest.raises(OnvifError):
        client.continuous_move("Profile_1", pan=float("nan"))
    with pytest.raises(OnvifError):
        client.absolute_move("", pan=0.0, tilt=0.0)


def test_malformed_soap_raises_onvif_error_for_every_parser():
    with pytest.raises(OnvifError):
        parse_device_information("<broken")
    with pytest.raises(OnvifError):
        parse_profiles(b"<s:Envelope xmlns:s='http://www.w3.org/2003/05/soap-envelope'/>")
    with pytest.raises(OnvifError):
        parse_stream_uri("<not-a-soap-envelope/>")
    with pytest.raises(OnvifError):
        parse_services("<s:Envelope xmlns:s='http://www.w3.org/2003/05/soap-envelope'>"
                       "<s:Body/></s:Envelope>")
    with pytest.raises(OnvifError):
        parse_presets("not xml")

    client, _ = make_client(lambda url, body: b"<broken")
    # services() falls back instead of raising; the rest must raise OnvifError.
    assert client.services() == {DEVICE_NS: client.device_url}
    for call in (
        client.device_information,
        client.profiles,
        lambda: client.stream_uri("Profile_1"),
        lambda: client.presets("Profile_1"),
        lambda: client.continuous_move("Profile_1"),
        lambda: client.stop_ptz("Profile_1"),
        lambda: client.absolute_move("Profile_1", 0.0, 0.0),
    ):
        with pytest.raises(OnvifError):
            call()


def test_soap_fault_raises_onvif_error():
    client, _ = make_client(lambda url, body: FAULT_XML)
    with pytest.raises(OnvifError) as excinfo:
        client.device_information()
    text = str(excinfo.value).lower()
    assert "fault" in text
    assert "action not supported" in text


def test_locked_camera_auth_error_raises_and_redacts_password():
    def locked(url, body):
        return HTTPError(
            url,
            401,
            "Unauthorized",
            {},
            io.BytesIO(("locked admin:s3cret " + url).encode("utf-8")),
        )

    client, _ = make_client(locked)
    with pytest.raises(OnvifError) as excinfo:
        client.device_information()
    text = str(excinfo.value)
    assert "401" in text or "auth" in text.lower()
    assert "s3cret" not in text


def test_transport_error_raises_sanitized_onvif_error():
    def broken(url, body):
        return OSError("socket failed for admin:s3cret")

    client, _ = make_client(broken)
    with pytest.raises(OnvifError) as excinfo:
        client.device_information()
    text = str(excinfo.value)
    assert "socket failed" in text
    assert "s3cret" not in text


def test_client_construction_options_and_validation():
    client = OnvifClient("10.0.0.5", port=8080)
    assert client.device_url == "http://10.0.0.5:8080/onvif/device_service"
    tls_client = OnvifClient("cam.local", tls=True)
    assert tls_client.device_url == "https://cam.local/onvif/device_service"
    explicit = OnvifClient(
        "cam.local", endpoint="http://10.1.1.9/custom/device"
    )
    assert explicit.device_url == "http://10.1.1.9/custom/device"
    with pytest.raises(OnvifError):
        OnvifClient("")
    with pytest.raises(OnvifError):
        OnvifClient("10.0.0.5", port=70000)
