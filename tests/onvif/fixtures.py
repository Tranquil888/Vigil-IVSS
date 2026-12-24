"""Recorded ONVIF SOAP fixtures used by the unit tests (no network)."""

DEVICE_NS = "http://www.onvif.org/ver10/device/wsdl"
MEDIA_NS = "http://www.onvif.org/ver10/media/wsdl"
PTZ_NS = "http://www.onvif.org/ver20/ptz/wsdl"
SCHEMA_NS = "http://www.onvif.org/ver10/schema"
SOAP_NS = "http://www.w3.org/2003/05/soap-envelope"

ENVELOPE_OPEN = (
    '<?xml version="1.0" encoding="UTF-8"?>\n'
    '<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope" '
    'xmlns:tds="http://www.onvif.org/ver10/device/wsdl" '
    'xmlns:trt="http://www.onvif.org/ver10/media/wsdl" '
    'xmlns:tptz="http://www.onvif.org/ver20/ptz/wsdl" '
    'xmlns:tt="http://www.onvif.org/ver10/schema">\n'
    "  <s:Body>\n"
)
ENVELOPE_CLOSE = "  </s:Body>\n</s:Envelope>\n"

DEVICE_INFO_XML = (
    ENVELOPE_OPEN
    + """    <tds:GetDeviceInformationResponse>
      <tds:Manufacturer>Acme Cameras</tds:Manufacturer>
      <tds:Model>AC-1000</tds:Model>
      <tds:FirmwareVersion>1.2.3</tds:FirmwareVersion>
      <tds:SerialNumber>SN-42</tds:SerialNumber>
      <tds:HardwareId>HW-7</tds:HardwareId>
    </tds:GetDeviceInformationResponse>
"""
    + ENVELOPE_CLOSE
)

PROFILES_XML = (
    ENVELOPE_OPEN
    + """    <trt:GetProfilesResponse>
      <trt:Profiles token="Profile_1" fixed="true">
        <tt:Name>Main</tt:Name>
        <tt:VideoSourceConfiguration token="VideoSource_1">
          <tt:Name>VideoSource</tt:Name>
        </tt:VideoSourceConfiguration>
        <tt:VideoEncoderConfiguration token="VideoEncoder_1"/>
      </trt:Profiles>
      <trt:Profiles token="Profile_2" fixed="false">
        <tt:Name>Sub</tt:Name>
        <tt:VideoEncoderConfiguration token="VideoEncoder_2"/>
      </trt:Profiles>
      <trt:Profiles token="Profile_3" fixed="false">
        <tt:Name>Third</tt:Name>
        <tt:VideoEncoderConfiguration token="VideoEncoder_3"/>
      </trt:Profiles>
    </trt:GetProfilesResponse>
"""
    + ENVELOPE_CLOSE
)

ENCODER_CONFIGS_XML = (
    ENVELOPE_OPEN
    + """    <trt:GetVideoEncoderConfigurationsResponse>
      <trt:Configurations token="VideoEncoder_1">
        <tt:Name>MainEncoder</tt:Name>
        <tt:Encoding>H264</tt:Encoding>
        <tt:Resolution>
          <tt:Width>1920</tt:Width>
          <tt:Height>1080</tt:Height>
        </tt:Resolution>
        <tt:RateControl>
          <tt:FrameRateLimit>25</tt:FrameRateLimit>
          <tt:EncodingInterval>1</tt:EncodingInterval>
          <tt:BitrateLimit>4096</tt:BitrateLimit>
        </tt:RateControl>
      </trt:Configurations>
      <trt:Configurations token="VideoEncoder_2">
        <tt:Name>SubEncoder</tt:Name>
        <tt:Encoding>H264</tt:Encoding>
        <tt:Resolution>
          <tt:Width>640</tt:Width>
          <tt:Height>480</tt:Height>
        </tt:Resolution>
        <tt:RateControl>
          <tt:FrameRateLimit>15</tt:FrameRateLimit>
        </tt:RateControl>
      </trt:Configurations>
      <trt:Configurations token="VideoEncoder_3">
        <tt:Name>ThirdEncoder</tt:Name>
        <tt:Encoding>H265</tt:Encoding>
        <tt:Resolution>
          <tt:Width>1280</tt:Width>
          <tt:Height>720</tt:Height>
        </tt:Resolution>
        <tt:RateControl>
          <tt:FrameRateLimit>10</tt:FrameRateLimit>
        </tt:RateControl>
      </trt:Configurations>
    </trt:GetVideoEncoderConfigurationsResponse>
"""
    + ENVELOPE_CLOSE
)

STREAM_URI_XML = (
    ENVELOPE_OPEN
    + """    <trt:GetStreamUriResponse>
      <trt:MediaUri>
        <tt:Uri>rtsp://10.0.0.5:554/Streaming/Channels/101</tt:Uri>
        <tt:InvalidAfterConnect>false</tt:InvalidAfterConnect>
        <tt:InvalidAfterReboot>false</tt:InvalidAfterReboot>
        <tt:Timeout>PT60S</tt:Timeout>
      </trt:MediaUri>
    </trt:GetStreamUriResponse>
"""
    + ENVELOPE_CLOSE
)

EMPTY_STREAM_URI_XML = (
    ENVELOPE_OPEN
    + """    <trt:GetStreamUriResponse>
      <trt:MediaUri>
        <tt:Uri></tt:Uri>
      </trt:MediaUri>
    </trt:GetStreamUriResponse>
"""
    + ENVELOPE_CLOSE
)

SERVICES_XML = (
    ENVELOPE_OPEN
    + """    <tds:GetServicesResponse>
      <tds:Service>
        <tds:Namespace>http://www.onvif.org/ver10/device/wsdl</tds:Namespace>
        <tds:XAddr>http://10.0.0.5/onvif/device_service</tds:XAddr>
        <tds:Version>
          <tt:Major>2</tt:Major>
          <tt:Minor>0</tt:Minor>
        </tds:Version>
      </tds:Service>
      <tds:Service>
        <tds:Namespace>http://www.onvif.org/ver10/media/wsdl</tds:Namespace>
        <tds:XAddr>http://10.0.0.5/onvif/media_service</tds:XAddr>
        <tds:Version>
          <tt:Major>2</tt:Major>
          <tt:Minor>0</tt:Minor>
        </tds:Version>
      </tds:Service>
      <tds:Service>
        <tds:Namespace>http://www.onvif.org/ver20/ptz/wsdl</tds:Namespace>
        <tds:XAddr>http://10.0.0.5/onvif/ptz_service</tds:XAddr>
        <tds:Version>
          <tt:Major>2</tt:Major>
          <tt:Minor>0</tt:Minor>
        </tds:Version>
      </tds:Service>
    </tds:GetServicesResponse>
"""
    + ENVELOPE_CLOSE
)

PTZ_OK_XML = (
    ENVELOPE_OPEN
    + "    <tptz:ContinuousMoveResponse/>\n"
    + ENVELOPE_CLOSE
)

PRESETS_XML = (
    ENVELOPE_OPEN
    + """    <tptz:GetPresetsResponse>
      <tptz:Preset token="Preset_1">
        <tt:Name>Home</tt:Name>
      </tptz:Preset>
      <tptz:Preset token="Preset_2">
        <tt:Name>Gate</tt:Name>
      </tptz:Preset>
    </tptz:GetPresetsResponse>
"""
    + ENVELOPE_CLOSE
)

FAULT_XML = (
    '<?xml version="1.0" encoding="UTF-8"?>\n'
    '<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope">\n'
    "  <s:Body>\n"
    "    <s:Fault>\n"
    "      <s:Code>\n"
    "        <s:Value>s:Sender</s:Value>\n"
    "        <s:Subcode>\n"
    "          <s:Value>ter:ActionNotSupported</s:Value>\n"
    "        </s:Subcode>\n"
    "      </s:Code>\n"
    "      <s:Reason>\n"
    '        <s:Text xml:lang="en">Action not supported</s:Text>\n'
    "      </s:Reason>\n"
    "    </s:Fault>\n"
    "  </s:Body>\n"
    "</s:Envelope>\n"
)

PROBE_MATCHES_XML = """<?xml version="1.0" encoding="UTF-8"?>
<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope"
            xmlns:a="http://schemas.xmlsoap.org/ws/2004/08/addressing"
            xmlns:d="http://schemas.xmlsoap.org/ws/2005/04/discovery"
            xmlns:dn="http://www.onvif.org/ver10/network/wsdl">
  <s:Header>
    <a:Action>http://schemas.xmlsoap.org/ws/2005/04/discovery/ProbeMatches</a:Action>
  </s:Header>
  <s:Body>
    <d:ProbeMatches>
      <d:ProbeMatch>
        <a:EndpointReference>
          <a:Address>urn:uuid:11111111-2222-3333-4444-555555555555</a:Address>
        </a:EndpointReference>
        <d:Types>dn:NetworkVideoTransmitter</d:Types>
        <d:Scopes>onvif://www.onvif.org/type/video_encoder onvif://www.onvif.org/name/Acme</d:Scopes>
        <d:XAddrs>http://10.0.0.5/onvif/device_service http://[fe80::1]/onvif/device_service</d:XAddrs>
        <d:MetadataVersion>1</d:MetadataVersion>
      </d:ProbeMatch>
      <d:ProbeMatch>
        <a:EndpointReference>
          <a:Address>urn:uuid:aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee</a:Address>
        </a:EndpointReference>
        <d:Types>dn:NetworkVideoTransmitter tds:Device</d:Types>
        <d:Scopes>onvif://www.onvif.org/name/Gate</d:Scopes>
        <d:XAddrs>http://192.168.1.50:8080/onvif/device_service</d:XAddrs>
      </d:ProbeMatch>
    </d:ProbeMatches>
  </s:Body>
</s:Envelope>
"""

EMPTY_PROBE_MATCHES_XML = """<?xml version="1.0" encoding="UTF-8"?>
<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope"
            xmlns:d="http://schemas.xmlsoap.org/ws/2005/04/discovery">
  <s:Body>
    <d:ProbeMatches/>
  </s:Body>
</s:Envelope>
"""
