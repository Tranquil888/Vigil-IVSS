"""SOAP envelope builders and local-name based ONVIF response parsers."""

from __future__ import annotations

import base64
import datetime
import hashlib
import math
import os
import re
import xml.etree.ElementTree as ET
from typing import Dict, List, Optional, Tuple
from xml.sax.saxutils import escape, quoteattr

from .errors import OnvifError
from .models import OnvifProfile

SOAP_NS = "http://www.w3.org/2003/05/soap-envelope"
DEVICE_NS = "http://www.onvif.org/ver10/device/wsdl"
MEDIA_NS = "http://www.onvif.org/ver10/media/wsdl"
PTZ_NS = "http://www.onvif.org/ver20/ptz/wsdl"
SCHEMA_NS = "http://www.onvif.org/ver10/schema"
WSSE_NS = "http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-wssecurity-secext-1.0.xsd"
WSU_NS = "http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-wssecurity-utility-1.0.xsd"
PASSWORD_TEXT_TYPE = (
    "http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-username-token-profile-1.0#PasswordText"
)
PASSWORD_DIGEST_TYPE = (
    "http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-username-token-profile-1.0#PasswordDigest"
)
BASE64_ENCODING_TYPE = (
    "http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-soap-message-security-1.0#Base64Binary"
)

DEVICE_INFO_KEYS = (
    "manufacturer",
    "model",
    "firmwareVersion",
    "serialNumber",
    "hardwareId",
)

_DEVICE_FIELD_NAMES = {
    "manufacturer": "manufacturer",
    "model": "model",
    "firmwareversion": "firmwareVersion",
    "serialnumber": "serialNumber",
    "hardwareid": "hardwareId",
}


def local_name(tag) -> str:
    if not isinstance(tag, str):
        return ""
    return tag.rsplit("}", 1)[-1]


def _raw_bytes(data) -> bytes:
    if isinstance(data, bytes):
        return data
    if isinstance(data, bytearray):
        return bytes(data)
    if isinstance(data, str):
        return data.encode("utf-8")
    raise OnvifError("malformed ONVIF SOAP response")


def direct_children(element, name: str) -> List[ET.Element]:
    return [child for child in list(element) if local_name(child.tag) == name]


def direct_first(element, name: str) -> Optional[ET.Element]:
    if element is None:
        return None
    for child in list(element):
        if local_name(child.tag) == name:
            return child
    return None


def iter_local(root, name: str):
    for element in root.iter():
        if local_name(element.tag) == name:
            yield element


def find_first_local(root, name: str) -> Optional[ET.Element]:
    for element in root.iter():
        if local_name(element.tag) == name:
            return element
    return None


def _fault_message(root) -> str:
    fault = find_first_local(root, "Fault")
    if fault is None:
        return ""
    parts = []  # type: List[str]
    for element in fault.iter():
        if element is fault:
            continue
        name = local_name(element.tag)
        if name in ("Text", "faultstring", "Value"):
            text = (element.text or "").strip()
            if text and text not in parts:
                parts.append(text)
    return ": ".join(parts) if parts else "unknown SOAP fault"


def parse_soap(data) -> ET.Element:
    raw = _raw_bytes(data)
    try:
        root = ET.fromstring(raw)
    except (ET.ParseError, ValueError, TypeError):
        raise OnvifError("malformed ONVIF SOAP response") from None
    if local_name(root.tag) != "Envelope":
        raise OnvifError("malformed ONVIF SOAP response: missing envelope")
    if direct_first(root, "Body") is None:
        raise OnvifError("malformed ONVIF SOAP response: missing body")
    fault = _fault_message(root)
    if fault:
        raise OnvifError("ONVIF fault: " + fault)
    return root


def _int_child(element, name: str) -> int:
    child = direct_first(element, name)
    if child is None:
        return 0
    try:
        return int(float((child.text or "").strip()))
    except (TypeError, ValueError):
        return 0


def _float_child(element, name: str) -> float:
    child = direct_first(element, name)
    if child is None:
        return 0.0
    try:
        return float((child.text or "").strip())
    except (TypeError, ValueError):
        return 0.0


def device_information_from_root(root) -> Dict[str, str]:
    response = find_first_local(root, "GetDeviceInformationResponse")
    if response is None:
        raise OnvifError(
            "malformed SOAP response: missing GetDeviceInformationResponse"
        )
    info = {key: "" for key in DEVICE_INFO_KEYS}
    for child in list(response):
        key = _DEVICE_FIELD_NAMES.get(local_name(child.tag).lower())
        if key:
            info[key] = (child.text or "").strip()
    return info


def profiles_items_from_root(root) -> List[Tuple[OnvifProfile, str]]:
    response = find_first_local(root, "GetProfilesResponse")
    if response is None:
        raise OnvifError("malformed SOAP response: missing GetProfilesResponse")
    items = []  # type: List[Tuple[OnvifProfile, str]]
    for element in direct_children(response, "Profiles"):
        token = element.attrib.get("token", "")
        name_el = direct_first(element, "Name")
        name = (name_el.text or "").strip() if name_el is not None else ""
        encoding = ""
        width = 0
        height = 0
        fps = 0.0
        ref_token = ""
        for encoder in direct_children(element, "VideoEncoderConfiguration"):
            if not ref_token:
                ref_token = encoder.attrib.get("token", "")
            enc_el = direct_first(encoder, "Encoding")
            if enc_el is not None and not encoding:
                encoding = (enc_el.text or "").strip()
            resolution = direct_first(encoder, "Resolution")
            if resolution is not None:
                if not width:
                    width = _int_child(resolution, "Width")
                if not height:
                    height = _int_child(resolution, "Height")
            rate = direct_first(encoder, "RateControl")
            if rate is not None and not fps:
                fps = _float_child(rate, "FrameRateLimit")
        profile = OnvifProfile(
            token=token,
            name=name,
            encoding=encoding,
            width=width,
            height=height,
            fps=fps,
        )
        items.append((profile, ref_token))
    return items


def encoder_configs_from_root(root) -> Dict[str, Dict[str, object]]:
    response = find_first_local(root, "GetVideoEncoderConfigurationsResponse")
    if response is None:
        raise OnvifError(
            "malformed SOAP response: missing GetVideoEncoderConfigurationsResponse"
        )
    configs = {}  # type: Dict[str, Dict[str, object]]
    for element in direct_children(response, "Configurations"):
        token = element.attrib.get("token", "")
        if not token:
            continue
        name_el = direct_first(element, "Name")
        enc_el = direct_first(element, "Encoding")
        resolution = direct_first(element, "Resolution")
        rate = direct_first(element, "RateControl")
        configs[token] = {
            "name": (name_el.text or "").strip() if name_el is not None else "",
            "encoding": (enc_el.text or "").strip() if enc_el is not None else "",
            "width": _int_child(resolution, "Width") if resolution is not None else 0,
            "height": _int_child(resolution, "Height") if resolution is not None else 0,
            "fps": (
                _float_child(rate, "FrameRateLimit") if rate is not None else 0.0
            ),
        }
    return configs


def stream_uri_from_root(root) -> str:
    response = find_first_local(root, "GetStreamUriResponse")
    if response is None:
        raise OnvifError("malformed SOAP response: missing GetStreamUriResponse")
    media_uri = direct_first(response, "MediaUri")
    if media_uri is None:
        media_uri = find_first_local(response, "MediaUri")
    if media_uri is None:
        raise OnvifError("malformed SOAP response: missing MediaUri")
    uri_el = direct_first(media_uri, "Uri")
    uri = (uri_el.text or "").strip() if uri_el is not None else ""
    if not uri:
        raise OnvifError("ONVIF returned an empty stream URI")
    return uri


def services_from_root(root) -> Dict[str, str]:
    response = find_first_local(root, "GetServicesResponse")
    if response is None:
        raise OnvifError("malformed SOAP response: missing GetServicesResponse")
    services = {}  # type: Dict[str, str]
    for element in direct_children(response, "Service"):
        ns_el = direct_first(element, "Namespace")
        xaddr_el = direct_first(element, "XAddr")
        namespace = (ns_el.text or "").strip() if ns_el is not None else ""
        xaddr = (xaddr_el.text or "").strip() if xaddr_el is not None else ""
        if namespace and xaddr:
            services[namespace] = xaddr
    return services


def presets_from_root(root) -> List[Dict[str, str]]:
    response = find_first_local(root, "GetPresetsResponse")
    if response is None:
        raise OnvifError("malformed SOAP response: missing GetPresetsResponse")
    presets = []  # type: List[Dict[str, str]]
    for element in direct_children(response, "Preset"):
        token = element.attrib.get("token", "")
        name_el = direct_first(element, "Name")
        name = (name_el.text or "").strip() if name_el is not None else ""
        presets.append({"token": token, "name": name})
    return presets


def parse_device_information(data) -> Dict[str, str]:
    return device_information_from_root(parse_soap(data))


def parse_profiles(data) -> List[OnvifProfile]:
    return [profile for profile, _ in profiles_items_from_root(parse_soap(data))]


def parse_stream_uri(data) -> str:
    return stream_uri_from_root(parse_soap(data))


def parse_services(data) -> Dict[str, str]:
    return services_from_root(parse_soap(data))


def parse_presets(data) -> List[Dict[str, str]]:
    return presets_from_root(parse_soap(data))


def _xml_attr(value: str) -> str:
    text = str(value)
    return '"' + text.replace("&", "&amp;").replace("<", "&lt;").replace('"', "&quot;") + '"'


def wsse_username_token_header(
    username: str,
    password: str,
    *,
    nonce: Optional[bytes] = None,
    created: Optional[str] = None,
    digest: bool = False,
) -> str:
    """Build a WS-Security UsernameToken ``wsse:Security`` header.

    PasswordText (with nonce/created) is the interoperable default for ONVIF
    devices; ``digest=True`` computes the standard PasswordDigest.
    """
    nonce_bytes = nonce if nonce is not None else os.urandom(16)
    created_text = created or (
        datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    )
    nonce_b64 = base64.b64encode(nonce_bytes).decode("ascii")
    user_text = escape(str(username or ""))
    if digest:
        password_type = PASSWORD_DIGEST_TYPE
        raw = hashlib.sha1(
            nonce_bytes + created_text.encode("utf-8") + str(password or "").encode("utf-8")
        ).digest()
        secret_text = escape(base64.b64encode(raw).decode("ascii"))
    else:
        password_type = PASSWORD_TEXT_TYPE
        secret_text = escape(str(password or ""))
    return (
        '<wsse:Security xmlns:wsse="%s" xmlns:wsu="%s">'
        "<wsse:UsernameToken>"
        "<wsse:Username>%s</wsse:Username>"
        "<wsse:Password Type=%s>%s</wsse:Password>"
        "<wsse:Nonce EncodingType=%s>%s</wsse:Nonce>"
        "<wsu:Created>%s</wsu:Created>"
        "</wsse:UsernameToken>"
        "</wsse:Security>"
        % (
            WSSE_NS,
            WSU_NS,
            user_text,
            _xml_attr(password_type),
            secret_text,
            _xml_attr(BASE64_ENCODING_TYPE),
            escape(nonce_b64),
            escape(created_text),
        )
    )


ws_security_header = wsse_username_token_header


def inject_wsse_header(
    body_xml: str,
    username: str,
    password: str,
    *,
    digest: bool = False,
    nonce: Optional[bytes] = None,
    created: Optional[str] = None,
) -> str:
    """Insert a WS-Security header into an existing SOAP envelope."""
    text = str(body_xml or "")
    security = wsse_username_token_header(
        username,
        password,
        nonce=nonce,
        created=created,
        digest=digest,
    )
    if "<wsse:Security" in text:
        return text
    header_match = re.search(r"</([A-Za-z0-9_.-]+:)?Header\s*>", text)
    if header_match:
        return text[: header_match.start()] + security + text[header_match.start() :]
    envelope_match = re.search(r"<((?:[A-Za-z0-9_.-]+:)?Envelope)\b[^>]*>", text)
    if not envelope_match:
        return text
    prefix = ""
    if ":" in envelope_match.group(1):
        prefix = envelope_match.group(1).split(":", 1)[0] + ":"
    insertion = "<%sHeader>%s</%sHeader>" % (prefix, security, prefix)
    end = envelope_match.end()
    return text[:end] + insertion + text[end:]


def _envelope(body: str) -> str:
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<s:Envelope xmlns:s="%s" xmlns:tds="%s" xmlns:trt="%s" '
        'xmlns:tptz="%s" xmlns:tt="%s">'
        "<s:Body>%s</s:Body>"
        "</s:Envelope>"
        % (SOAP_NS, DEVICE_NS, MEDIA_NS, PTZ_NS, SCHEMA_NS, body)
    )


def device_get_information_body() -> str:
    return _envelope("<tds:GetDeviceInformation/>")


def device_get_services_body() -> str:
    return _envelope(
        "<tds:GetServices><tds:IncludeCapability>false</tds:IncludeCapability>"
        "</tds:GetServices>"
    )


def media_get_profiles_body() -> str:
    return _envelope("<trt:GetProfiles/>")


def media_get_video_encoder_configurations_body() -> str:
    return _envelope("<trt:GetVideoEncoderConfigurations/>")


def media_get_stream_uri_body(profile_token: str) -> str:
    return _envelope(
        "<trt:GetStreamUri><trt:StreamSetup>"
        "<tt:Stream>RTP-Unicast</tt:Stream>"
        "<tt:Transport><tt:Protocol>RTSP</tt:Protocol></tt:Transport>"
        "</trt:StreamSetup>"
        "<trt:ProfileToken>%s</trt:ProfileToken>"
        "</trt:GetStreamUri>" % escape(str(profile_token))
    )


def _axis(value) -> str:
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise OnvifError("invalid PTZ value") from None
    if not math.isfinite(number):
        raise OnvifError("invalid PTZ value")
    text = ("%.6f" % number).rstrip("0").rstrip(".")
    if text in ("", "-0"):
        text = "0"
    return text


def ptz_continuous_move_body(
    profile_token: str, pan: float, tilt: float, zoom: float
) -> str:
    return _envelope(
        "<tptz:ContinuousMove>"
        "<tptz:ProfileToken>%s</tptz:ProfileToken>"
        "<tptz:Velocity>"
        '<tt:PanTilt x="%s" y="%s"/>'
        '<tt:Zoom x="%s"/>'
        "</tptz:Velocity>"
        "</tptz:ContinuousMove>"
        % (
            escape(str(profile_token)),
            _axis(pan),
            _axis(tilt),
            _axis(zoom),
        )
    )


def ptz_stop_body(profile_token: str, pan_tilt: bool, zoom: bool) -> str:
    return _envelope(
        "<tptz:Stop>"
        "<tptz:ProfileToken>%s</tptz:ProfileToken>"
        "<tptz:PanTilt>%s</tptz:PanTilt>"
        "<tptz:Zoom>%s</tptz:Zoom>"
        "</tptz:Stop>"
        % (
            escape(str(profile_token)),
            "true" if pan_tilt else "false",
            "true" if zoom else "false",
        )
    )


def ptz_absolute_move_body(
    profile_token: str, pan: float, tilt: float, zoom: float
) -> str:
    return _envelope(
        "<tptz:AbsoluteMove>"
        "<tptz:ProfileToken>%s</tptz:ProfileToken>"
        "<tptz:Position>"
        '<tt:PanTilt x="%s" y="%s"/>'
        '<tt:Zoom x="%s"/>'
        "</tptz:Position>"
        "</tptz:AbsoluteMove>"
        % (
            escape(str(profile_token)),
            _axis(pan),
            _axis(tilt),
            _axis(zoom),
        )
    )


def ptz_get_presets_body(profile_token: str) -> str:
    return _envelope(
        "<tptz:GetPresets>"
        "<tptz:ProfileToken>%s</tptz:ProfileToken>"
        "</tptz:GetPresets>" % escape(str(profile_token))
    )
