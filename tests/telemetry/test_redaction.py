from vigil.telemetry.redaction import redact_text


def test_camera_credentials_are_removed():
    text = "connecting to rtsp://admin:hunter2@10.0.0.5:554/sub"
    cleaned = redact_text(text)
    assert "hunter2" not in cleaned
    assert "admin" not in cleaned
    assert "rtsp://10.0.0.5:554/sub" in cleaned


def test_bearer_token_is_removed():
    cleaned = redact_text("Authorization: Bearer abc.def.ghi")
    assert "abc.def.ghi" not in cleaned
    assert "[redacted]" in cleaned


def test_password_assignment_is_removed():
    cleaned = redact_text("password=letmein token: 12345 api_key=zzz")
    assert "letmein" not in cleaned
    assert "12345" not in cleaned
    assert "zzz" not in cleaned


def test_embedding_vector_is_omitted():
    vector = "[" + ", ".join("%.6f" % (i / 100.0) for i in range(128)) + "]"
    cleaned = redact_text("embedding=" + vector)
    assert "omitted" in cleaned
    assert "0.000000" not in cleaned


def test_plain_text_is_untouched():
    assert redact_text("camera front started") == "camera front started"


def test_stream_scheme_credentials_are_redacted():
    cleaned = redact_text("publishing rtmp://user:pass@host/live and srt://a:b@host:9000")
    assert "user" not in cleaned
    assert "pass" not in cleaned
    assert "a:b" not in cleaned
    assert "rtmp://host/live" in cleaned


def test_basic_auth_and_password_with_at_are_redacted():
    cleaned = redact_text(
        "Authorization: Basic dXNlcjpwYXNz and rtsp://user:pa@ss@host/stream"
    )
    assert "dXNlcjpwYXNz" not in cleaned
    assert "pa@ss" not in cleaned
    assert "rtsp://host/stream" in cleaned
    digest = redact_text(
        'Authorization: Digest username="op", realm="cam", response="deadbeef"'
    )
    for value in ("op", "cam", "deadbeef"):
        assert value not in digest


def test_query_credentials_are_redacted():
    cleaned = redact_text(
        "http://host/cgi?loginuse=admin&loginpas=secret&page=2"
    )
    assert "admin" not in cleaned
    assert "secret" not in cleaned
    assert "page=2" in cleaned
    cleaned = redact_text("http://host/?user=operator&page=2")
    assert "operator" not in cleaned
    assert "page=2" in cleaned
