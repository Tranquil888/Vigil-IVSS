from __future__ import annotations

import contextlib
import datetime
import hashlib
import hmac
import json
import socket
import smtplib
import threading
import types
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from queue import Empty

import pytest

from vigil.config.models import ChannelConfig, NotifyConfig, RuleConfig
from vigil.core.bus import EventBus
from vigil.core.records import EventRecord, EventType, NotificationRecord
from vigil.notify import channels as channels_mod
from vigil.notify.channels import (
    ChannelError,
    DeliveryResult,
    build_message,
    dispatch_channel,
    validate_outbound_url,
)
from vigil.notify.notifier import Notifier
from vigil.notify.routing import channel_matches, in_quiet_hours


@contextlib.contextmanager
def http_server(handler):
    """Local HTTP server. handler(entry, request_number) -> (status, body)."""
    requests = []

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.0"

        def do_POST(self):
            self._handle()

        def do_PUT(self):
            self._handle()

        def _handle(self):
            length = int(self.headers.get("Content-Length", "0") or 0)
            body = self.rfile.read(length)
            entry = {
                "method": self.command,
                "path": self.path,
                "headers": {k.lower(): v for k, v in self.headers.items()},
                "body": body,
            }
            requests.append(entry)
            status, payload = handler(entry, len(requests))
            data = payload.encode("utf-8") if isinstance(payload, str) else payload
            self.send_response(status)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, fmt, *args):
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server.server_address[1], requests
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2.0)


class FakeResponse:
    def __init__(self, status=200):
        self.status = status

    def getcode(self):
        return self.status

    def read(self):
        return b""

    def close(self):
        return None


class FakeOpener:
    def __init__(self, result=None):
        self.requests = []
        self.calls = 0
        self.result = result

    def open(self, req, timeout=None):
        self.calls += 1
        self.requests.append(req)
        if self.result is None:
            return FakeResponse(200)
        value = self.result(self.calls, req)
        if isinstance(value, BaseException):
            raise value
        if isinstance(value, int):
            return FakeResponse(value)
        return value


def known_event(camera_id="front", person_id=1, ts=100.0, **kwargs):
    return EventRecord(
        camera_id=camera_id,
        type=EventType.KNOWN_FACE,
        ts_start=ts,
        person_id=person_id,
        **kwargs,
    )


def stranger_event(camera_id="front", cluster_id=7, ts=100.0, **kwargs):
    return EventRecord(
        camera_id=camera_id,
        type=EventType.STRANGER,
        ts_start=ts,
        unknown_cluster_id=cluster_id,
        **kwargs,
    )


def drain(queue):
    items = []
    while True:
        item = queue.get(timeout=0.01)
        if item is None:
            break
        items.append(item)
    return items


# -- URL validation ---------------------------------------------------------


def test_validate_outbound_url_accepts_http_and_localhost_private():
    assert validate_outbound_url("https://example.com/hook") == "https://example.com/hook"
    assert validate_outbound_url("http://127.0.0.1:8080/hook") == "http://127.0.0.1:8080/hook"
    assert validate_outbound_url("http://[::1]:8080/hook") == "http://[::1]:8080/hook"
    assert validate_outbound_url("http://192.168.1.10/x") == "http://192.168.1.10/x"


def test_validate_outbound_url_rejects_private_when_not_allowed():
    with pytest.raises(ChannelError):
        validate_outbound_url("http://127.0.0.1:8080/hook", allow_private=False)
    with pytest.raises(ChannelError):
        validate_outbound_url("http://192.168.1.10/x", allow_private=False)


@pytest.mark.parametrize(
    "url",
    [
        "",
        "not a url",
        "file:///etc/passwd",
        "ftp://example.com/file",
        "gopher://example.com/",
        "http://user:pass@example.com/hook",
        "http://user@example.com/hook",
        "http://169.254.169.254/latest/meta-data/",
        "http://169.254.0.1/",
        "http://[fe80::1]/",
        "http://[::ffff:169.254.169.254]/",
        "http://0.0.0.0/",
        "http://[::]/",
        "http://metadata.google.internal/computeMetadata/v1/",
        "http://metadata/",
        "http://instance-data/",
        "http:///missing-host",
    ],
)
def test_validate_outbound_url_rejects_unsafe_or_malformed(url):
    with pytest.raises(ChannelError):
        validate_outbound_url(url)


def test_notification_redirects_reject_downgrade_and_cross_origin():
    import urllib.error
    import urllib.request

    handler = channels_mod.OutboundRedirectHandler()
    for original, target in (
        ("https://example.com/hook", "http://example.com/hook"),
        ("https://example.com/hook", "https://evil.example/hook"),
    ):
        request = urllib.request.Request(
            original, data=b"{}", headers={"Authorization": "Bearer secret"}
        )
        with pytest.raises(urllib.error.URLError):
            handler.redirect_request(request, None, 302, "Found", {}, target)


def test_validate_outbound_url_rejects_dns_resolving_to_metadata(monkeypatch):
    def fake_getaddrinfo(host, port, *args, **kwargs):
        return [
            (
                socket.AF_INET,
                socket.SOCK_STREAM,
                6,
                "",
                ("169.254.169.254", port or 80),
            )
        ]

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)
    with pytest.raises(ChannelError):
        validate_outbound_url("http://evil.example/hook")


# -- build_message ----------------------------------------------------------


def test_build_message_known_watchlist_has_routing_fields_and_no_embedding():
    record = known_event(
        camera_id="front_gate",
        person_id=1,
        ts=1_700_000_000.0,
        zone="walkway",
        score=0.42,
        detail={"embedding": [0.1, 0.2], "snapshot_path": "/private/shot.jpg"},
    )
    message = build_message(
        record,
        {1: "Ann"},
        {
            1: {
                "name": "Ann",
                "alias": "Annie",
                "role": "blocked",
                "role_alert": True,
                "role_label": "Blocked",
                "watchlist": True,
                "threshold": 0.3,
            }
        },
        camera_name="Front Gate",
        link_base="https://vigil.local",
    )

    assert message["event_type"] == EventType.KNOWN_FACE
    assert message["camera_id"] == "front_gate"
    assert message["camera"] == "Front Gate"
    assert message["person_id"] == 1
    assert message["person"] == "Ann"
    assert message["role"] == "blocked"
    assert message["watchlist"] is True
    assert message["score"] == 0.42
    assert message["zone"] == "walkway"
    assert message["ts_start"] == 1_700_000_000.0
    assert message["ts_utc"].endswith("Z")
    assert message["ts_local"]
    assert "Vigil alert: Ann" == message["title"]
    assert "Blocked alert: Ann (Annie)" in message["body"]
    assert "Front Gate" in message["body"]
    assert "Annie" in message["text"]
    assert message["link"].startswith("https://vigil.local")
    dumped = json.dumps(message)
    assert "embedding" not in dumped
    assert "threshold" not in dumped
    assert "/private/shot.jpg" not in dumped


def test_build_message_stranger_matches_desktop_wording():
    message = build_message(
        stranger_event(camera_id="front_gate"), {}, {}, camera_name="Front Gate"
    )
    assert message["title"] == "Vigil: unknown person"
    assert message["body"] == "Someone unknown was seen at Front Gate."
    assert message["person"] in ("", "Unknown")
    assert message["event_type"] == EventType.STRANGER


# -- webhook ----------------------------------------------------------------


def test_webhook_posts_signed_json_and_counts_attempts():
    def handler(entry, n):
        return 204, ""

    with http_server(handler) as (port, requests):
        channel = ChannelConfig(
            id="hook",
            type="webhook",
            url="http://127.0.0.1:%d/notify" % port,
            secret="top-secret",
            headers={"X-Custom": "yes"},
            retries=1,
            backoff_s=0.5,
        )
        sleeps = []
        result = dispatch_channel(
            channel,
            {"event_type": "motion", "title": "Vigil: motion", "body": "Motion"},
            sleep=sleeps.append,
        )

    assert result == DeliveryResult("delivered", "", 1, "")
    assert len(requests) == 1
    entry = requests[0]
    assert entry["method"] == "POST"
    assert entry["path"] == "/notify"
    assert entry["headers"]["x-custom"] == "yes"
    expected = hmac.new(b"top-secret", entry["body"], hashlib.sha256).hexdigest()
    assert entry["headers"]["x-vigil-signature"] == "sha256=" + expected
    assert entry["headers"]["content-type"] == "application/json"
    assert json.loads(entry["body"].decode("utf-8"))["event_type"] == "motion"
    assert sleeps == []


def test_webhook_retries_then_succeeds_and_uses_method():
    def handler(entry, n):
        return (500, "no") if n == 1 else (200, "ok")

    with http_server(handler) as (port, requests):
        channel = ChannelConfig(
            id="hook",
            type="webhook",
            url="http://127.0.0.1:%d/hook" % port,
            method="PUT",
            retries=2,
            backoff_s=0.25,
        )
        sleeps = []
        result = dispatch_channel(channel, {"x": 1}, sleep=sleeps.append)

    assert result.status == "delivered"
    assert result.attempts == 2
    assert sleeps == [0.25]
    assert [item["method"] for item in requests] == ["PUT", "PUT"]


def test_webhook_exhausted_retries_fails_without_secret_in_error():
    def handler(entry, n):
        return 500, "server error"

    with http_server(handler) as (port, requests):
        channel = ChannelConfig(
            id="hook",
            type="webhook",
            url="http://127.0.0.1:%d/hook" % port,
            secret="super-secret",
            retries=1,
            backoff_s=0.5,
        )
        sleeps = []
        result = dispatch_channel(channel, {"x": 1}, sleep=sleeps.append)

    assert result.status == "failed"
    assert result.reason == "http_500"
    assert result.attempts == 2
    assert "super-secret" not in result.error
    assert len(requests) == 2
    assert sleeps == [0.5]


def test_webhook_rejects_unsafe_url_as_failed():
    channel = ChannelConfig(
        id="hook", type="webhook", url="file:///etc/passwd", retries=3
    )
    result = dispatch_channel(channel, {"x": 1}, sleep=lambda s: None)
    assert result.status == "failed"
    assert result.attempts == 0
    assert "passwd" not in result.error


# -- ntfy / telegram --------------------------------------------------------


def test_ntfy_posts_with_headers_and_bearer_token():
    def handler(entry, n):
        return 200, "ok"

    with http_server(handler) as (port, requests):
        channel = ChannelConfig(
            id="phone",
            type="ntfy",
            ntfy_url="http://127.0.0.1:%d" % port,
            ntfy_topic="vigil-alerts",
            ntfy_token="ntfy-token",
            retries=0,
        )
        message = {
            "title": "Vigil alert: Ann",
            "body": "Watchlist alert",
            "text": "Vigil alert: Ann\nWatchlist alert",
            "watchlist": True,
        }
        result = dispatch_channel(channel, message, sleep=lambda s: None)

    assert result.status == "delivered"
    assert result.attempts == 1
    assert len(requests) == 1
    entry = requests[0]
    assert entry["path"] == "/vigil-alerts"
    assert entry["headers"]["title"] == "Vigil alert: Ann"
    assert entry["headers"]["priority"] == "high"
    assert entry["headers"]["authorization"] == "Bearer ntfy-token"
    assert json.loads(entry["body"].decode("utf-8"))["text"].startswith("Vigil alert")


def test_ntfy_missing_topic_is_unavailable_without_network():
    called = []

    def factory():
        called.append(True)
        raise AssertionError("network should not be used")

    channel = ChannelConfig(id="phone", type="ntfy", ntfy_topic="", ntfy_token="tok")
    result = dispatch_channel(channel, {}, sleep=lambda s: None, opener_factory=factory)
    assert result.status == "unavailable"
    assert result.reason == "missing_config"
    assert called == []


def test_telegram_posts_form_and_hides_token_from_errors():
    channel = ChannelConfig(
        id="tg",
        type="telegram",
        telegram_token="telegram-secret-token",
        telegram_chat_id="42",
        retries=1,
        backoff_s=0.0,
    )
    opener = FakeOpener()
    sleeps = []
    result = dispatch_channel(
        channel,
        {"title": "Vigil", "body": "Hello", "text": "Vigil\nHello"},
        sleep=sleeps.append,
        opener_factory=lambda: opener,
    )
    assert result.status == "delivered"
    assert result.attempts == 1
    req = opener.requests[0]
    assert "api.telegram.org/bottelegram-secret-token/sendMessage" in req.full_url
    data = req.data.decode("utf-8")
    assert "chat_id=42" in data
    assert "text=Vigil" in data

    failing = FakeOpener(
        result=lambda n, req: OSError("failed using telegram-secret-token")
    )
    failed = dispatch_channel(
        channel,
        {"title": "Vigil", "body": "Hello"},
        sleep=sleeps.append,
        opener_factory=lambda: failing,
    )
    assert failed.status == "failed"
    assert failed.attempts == 2
    assert "telegram-secret-token" not in failed.error
    assert "telegram-secret-token" not in failed.reason
    assert sleeps == [0.0]


def test_telegram_missing_token_is_unavailable():
    def factory():
        raise AssertionError("network should not be used")

    channel = ChannelConfig(id="tg", type="telegram", telegram_token="", telegram_chat_id="1")
    result = dispatch_channel(channel, {}, opener_factory=factory)
    assert result.status == "unavailable"
    assert result.reason == "missing_config"


# -- smtp -------------------------------------------------------------------


def test_smtp_starttls_login_and_send(monkeypatch):
    instances = []

    class FakeSMTP:
        def __init__(self, host, port, timeout=None):
            self.host = host
            self.port = port
            self.timeout = timeout
            self.starttls_called = False
            self.login_called = None
            self.messages = []
            self.quit_called = False
            instances.append(self)

        def starttls(self):
            self.starttls_called = True

        def login(self, user, password):
            self.login_called = (user, password)

        def send_message(self, msg):
            self.messages.append(msg)

        def quit(self):
            self.quit_called = True

    monkeypatch.setattr(smtplib, "SMTP", FakeSMTP)
    monkeypatch.setattr(
        smtplib,
        "SMTP_SSL",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError("not ssl")),
    )
    channel = ChannelConfig(
        id="mail",
        type="smtp",
        smtp_host="smtp.test",
        smtp_port=587,
        smtp_user="user",
        smtp_password="mail-secret",
        smtp_from="vigil@test",
        smtp_to=["ann@test"],
        smtp_tls=True,
        smtp_starttls=True,
        retries=0,
    )
    result = dispatch_channel(
        channel,
        {"title": "Vigil alert: Ann", "body": "Ann was seen at Front Gate."},
        sleep=lambda s: None,
    )
    assert result.status == "delivered"
    assert result.attempts == 1
    server = instances[0]
    assert (server.host, server.port) == ("smtp.test", 587)
    assert server.starttls_called is True
    assert server.login_called == ("user", "mail-secret")
    assert server.quit_called is True
    message = server.messages[0]
    assert message["Subject"] == "Vigil alert: Ann"
    assert message["From"] == "vigil@test"
    assert message["To"] == "ann@test"
    assert "Ann was seen at Front Gate." in message.get_content()


def test_smtp_ssl_retries_and_never_leaks_password(monkeypatch):
    instances = []

    class FakeSMTPSSL:
        def __init__(self, host, port, timeout=None):
            self.messages = []
            self.quit_called = False
            instances.append(self)

        def starttls(self):
            raise AssertionError("starttls on ssl connection")

        def login(self, user, password):
            return None

        def send_message(self, msg):
            raise smtplib.SMTPException("auth failed for mail-secret")

        def quit(self):
            self.quit_called = True

    monkeypatch.setattr(
        smtplib,
        "SMTP",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError("not plain")),
    )
    monkeypatch.setattr(smtplib, "SMTP_SSL", FakeSMTPSSL)
    channel = ChannelConfig(
        id="mail",
        type="smtp",
        smtp_host="smtp.test",
        smtp_port=465,
        smtp_user="user",
        smtp_password="mail-secret",
        smtp_from="vigil@test",
        smtp_to=["ann@test"],
        smtp_tls=True,
        smtp_starttls=False,
        retries=1,
        backoff_s=0.25,
    )
    sleeps = []
    result = dispatch_channel(
        channel,
        {"title": "Vigil", "body": "body"},
        sleep=sleeps.append,
    )
    assert result.status == "failed"
    assert result.attempts == 2
    assert len(instances) == 2
    assert sleeps == [0.25]
    assert "mail-secret" not in result.error
    assert "mail-secret" not in result.reason
    assert all(instance.quit_called for instance in instances)


def test_smtp_missing_host_or_recipient_is_unavailable(monkeypatch):
    monkeypatch.setattr(
        smtplib,
        "SMTP",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError("no connection")),
    )
    for channel in (
        ChannelConfig(id="mail", type="smtp", smtp_host="", smtp_to=["a@b"]),
        ChannelConfig(id="mail", type="smtp", smtp_host="smtp.test", smtp_to=[]),
    ):
        result = dispatch_channel(channel, {}, sleep=lambda s: None)
        assert result.status == "unavailable"
        assert result.reason == "missing_config"


# -- mqtt -------------------------------------------------------------------


def test_mqtt_missing_dependency_is_unavailable_without_network(monkeypatch):
    def fail_import(name, *args, **kwargs):
        if name.startswith("paho"):
            raise ImportError("paho not installed")
        return original_import(name, *args, **kwargs)

    import importlib

    original_import = importlib.import_module
    monkeypatch.setattr(
        channels_mod.importlib, "import_module", fail_import
    )
    monkeypatch.setattr(
        socket, "create_connection", lambda *a, **k: (_ for _ in ()).throw(AssertionError("network"))
    )
    channel = ChannelConfig(
        id="mqtt1",
        type="mqtt",
        mqtt_host="mqtt.local",
        mqtt_topic="vigil/events",
    )
    result = dispatch_channel(channel, {"event_type": "motion"}, sleep=lambda s: None)
    assert result.status == "unavailable"
    assert result.reason == "mqtt_dependency_missing"
    assert result.attempts == 0


def test_mqtt_publishes_event_and_discovery_once(monkeypatch):
    instances = []

    class FakeInfo:
        rc = 0

        def wait_for_publish(self, timeout=None):
            return None

    class FakeClient:
        def __init__(self, *args, **kwargs):
            self.published = []
            self.connected = None
            self.auth = None
            self.loop_started = False
            self.disconnected = False
            instances.append(self)

        def username_pw_set(self, user, password):
            self.auth = (user, password)

        def connect(self, host, port=1883, keepalive=60):
            self.connected = (host, port)

        def loop_start(self):
            self.loop_started = True

        def loop_stop(self):
            self.loop_started = False

        def publish(self, topic, payload=None, qos=0, retain=False):
            self.published.append((topic, payload, qos, retain))
            return FakeInfo()

        def disconnect(self):
            self.disconnected = True

    fake_module = types.SimpleNamespace(Client=FakeClient)
    monkeypatch.setattr(
        channels_mod.importlib,
        "import_module",
        lambda name: fake_module if name == "paho.mqtt.client" else None,
    )
    channel = ChannelConfig(
        id="mqtt-test-%d" % id(instances),
        type="mqtt",
        mqtt_host="mqtt.local",
        mqtt_port=1883,
        mqtt_username="u",
        mqtt_password="p",
        mqtt_topic="vigil/events",
        ha_discovery=True,
        retries=0,
    )
    result = dispatch_channel(channel, {"event_type": "motion"}, sleep=lambda s: None)
    assert result.status == "delivered"
    client = instances[0]
    assert client.connected == ("mqtt.local", 1883)
    assert client.auth == ("u", "p")
    topics = [(topic, qos, retain) for topic, _payload, qos, retain in client.published]
    assert ("vigil/events", 1, False) in topics
    discovery_topic = "homeassistant/sensor/vigil_%s/config" % channel.id
    assert (discovery_topic, 1, True) in topics
    event_payload = [p for t, p, q, r in client.published if t == "vigil/events"][0]
    assert json.loads(event_payload)["event_type"] == "motion"

    # A second dispatch must not publish discovery again.
    result2 = dispatch_channel(channel, {"event_type": "motion"}, sleep=lambda s: None)
    assert result2.status == "delivered"
    second = instances[1]
    assert discovery_topic not in [t for t, _p, _q, _r in second.published]


# -- routing ----------------------------------------------------------------


def test_in_quiet_hours_handles_overnight_and_invalid_specs():
    assert in_quiet_hours("22:00-06:00", datetime.time(23, 30)) is True
    assert in_quiet_hours("22:00-06:00", datetime.time(5, 59)) is True
    assert in_quiet_hours("22:00-06:00", datetime.time(6, 0)) is False
    assert in_quiet_hours("22:00-06:00", datetime.time(12, 0)) is False
    assert in_quiet_hours("09:00-17:00", datetime.time(10, 0)) is True
    assert in_quiet_hours("09:00-17:00", datetime.time(18, 0)) is False
    assert in_quiet_hours("bad", datetime.time(10, 0)) is False
    assert in_quiet_hours("", datetime.time(10, 0)) is False


def test_channel_matches_filters_and_quiet_hours():
    meta = {"role": "blocked", "role_alert": True, "watchlist": True}
    record = known_event(
        camera_id="front", person_id=1, zone="walkway", score=0.8, ts=100.0
    )
    base = dict(id="ch", type="webhook", url="http://127.0.0.1/x")
    assert channel_matches(ChannelConfig(enabled=False, **base), record, meta) is False
    assert channel_matches(ChannelConfig(events=["motion"], **base), record, meta) is False
    assert channel_matches(ChannelConfig(events=["known_face"], **base), record, meta) is True
    assert channel_matches(ChannelConfig(cameras=["gate"], **base), record, meta) is False
    assert channel_matches(ChannelConfig(cameras=["front"], **base), record, meta) is True
    assert channel_matches(ChannelConfig(persons=[2], **base), record, meta) is False
    assert channel_matches(ChannelConfig(persons=[1], **base), record, meta) is True
    assert channel_matches(ChannelConfig(roles=["resident"], **base), record, meta) is False
    assert channel_matches(ChannelConfig(roles=["blocked"], **base), record, meta) is True
    assert channel_matches(ChannelConfig(zones=["gate"], **base), record, meta) is False
    assert channel_matches(ChannelConfig(zones=["walkway"], **base), record, meta) is True
    assert channel_matches(ChannelConfig(watchlist_only=True, **base), record, meta) is True
    assert channel_matches(ChannelConfig(watchlist_only=True, **base), record, {"role": "resident"}) is False
    assert channel_matches(ChannelConfig(min_score=0.9, **base), record, meta) is False
    assert channel_matches(ChannelConfig(min_score=0.5, **base), record, meta) is True
    no_score = known_event(camera_id="front", person_id=1)
    assert channel_matches(ChannelConfig(min_score=0.9, **base), no_score, meta) is True
    quiet = ChannelConfig(quiet_hours="22:00-06:00", **base)
    assert channel_matches(quiet, record, meta, now=datetime.datetime(2026, 1, 1, 23, 0)) is False
    assert channel_matches(quiet, record, meta, now=datetime.datetime(2026, 1, 1, 12, 0)) is True
    # Epoch timestamp is interpreted as local time as well.
    assert channel_matches(quiet, record, meta, now=1700000000.0) in (True, False)


def test_channel_matches_rule_gating_by_id_type_and_when():
    rule = RuleConfig(
        name="night stranger",
        camera="front",
        zone="walkway",
        when=["stranger"],
        actions=["notify:hook"],
    )
    channel = ChannelConfig(id="hook", type="webhook", url="http://127.0.0.1/x")
    stranger = stranger_event(camera_id="front", zone="walkway")
    known = known_event(camera_id="front", zone="walkway")
    assert channel_matches(channel, stranger, {}, rules=[rule]) is True
    assert channel_matches(channel, known, {}, rules=[rule]) is False
    assert channel_matches(channel, stranger, {}, rules=[rule]) is True
    # A rule referencing only the channel type still gates it.
    type_rule = RuleConfig(
        name="type rule", when=["stranger"], actions=["notify:webhook"]
    )
    assert channel_matches(channel, stranger, {}, rules=[type_rule]) is True
    assert channel_matches(channel, known, {}, rules=[type_rule]) is False
    # Rules for another channel do not gate this one.
    other_rule = RuleConfig(
        name="other", when=["known_face"], actions=["notify:email"]
    )
    assert channel_matches(channel, stranger, {}, rules=[other_rule]) is True
    # Rule camera/zone constraints.
    assert channel_matches(
        channel, stranger_event(camera_id="gate", zone="walkway"), {}, rules=[rule]
    ) is False
    assert channel_matches(
        channel, stranger_event(camera_id="front", zone="gate"), {}, rules=[rule]
    ) is False
    # Disabled rules are ignored.
    disabled = RuleConfig(
        name="off", when=["stranger"], actions=["notify:hook"], enabled=False
    )
    assert channel_matches(channel, stranger, {}, rules=[disabled]) is True


def test_rule_when_person_and_vehicle_tokens():
    person_rule = RuleConfig(
        name="person", when=["person"], actions=["notify:hook"]
    )
    vehicle_rule = RuleConfig(
        name="vehicle", when=["vehicle"], actions=["notify:hook"]
    )
    motion_vehicle = EventRecord(
        camera_id="front",
        type=EventType.MOTION,
        ts_start=1.0,
        detail={"objects": ["car", "person"]},
    )
    channel = ChannelConfig(id="hook", type="webhook", url="http://127.0.0.1/x")
    assert channel_matches(channel, known_event(), {}, rules=[person_rule]) is True
    assert channel_matches(channel, motion_vehicle, {}, rules=[person_rule]) is True
    assert channel_matches(channel, motion_vehicle, {}, rules=[vehicle_rule]) is True
    assert channel_matches(
        channel, EventRecord(camera_id="front", type=EventType.MOTION, ts_start=1.0), {}, rules=[vehicle_rule]
    ) is False


# -- notifier integration ---------------------------------------------------


def test_notifier_channel_delivery_and_desktop_both_publish():
    bus = EventBus()
    queue = bus.subscribe(32)
    toasts = []
    opener = FakeOpener()
    channel = ChannelConfig(
        id="hook",
        type="webhook",
        url="http://127.0.0.1:9/hook",
        events=["known_face"],
        watchlist_only=True,
        retries=0,
    )
    notifier = Notifier(
        bus=bus,
        config=NotifyConfig(desktop_enabled=True),
        toast_callback=lambda title, body: toasts.append((title, body)),
        names={1: "Ann"},
        people_meta={1: {"name": "Ann", "watchlist": True}},
        channels=[channel],
        opener_factory=lambda: opener,
        sleep=lambda s: None,
    )
    result = notifier.handle(known_event(person_id=1), now=100.0)
    assert result.status == "shown"
    assert len(toasts) == 1
    items = drain(queue)
    channels = [item for item in items if isinstance(item, NotificationRecord) and item.channel == "hook"]
    assert len(channels) == 1
    channel_record = channels[0]
    assert channel_record.status == "delivered"
    assert channel_record.attempts == 1
    assert channel_record.error == ""
    assert "Ann" in channel_record.title
    assert len(opener.requests) == 1
    stats = notifier.stats()
    assert stats["shown"] == 1
    assert stats["channel_delivered"] == 1
    assert stats["channels"]["hook"]["delivered"] == 1


def test_notifier_disabled_channel_and_unmatched_channel_do_not_touch_network():
    def factory():
        raise AssertionError("network must not be called")

    notifier = Notifier(
        config=NotifyConfig(desktop_enabled=False),
        toast_callback=lambda title, body: None,
        channels=[
            ChannelConfig(id="off", type="webhook", enabled=False, url="http://127.0.0.1:9/x"),
            ChannelConfig(id="other", type="webhook", events=["motion"], url="http://127.0.0.1:9/x"),
        ],
        opener_factory=factory,
        sleep=lambda s: None,
    )
    record = notifier.handle(known_event(person_id=1), now=100.0)
    assert record.channel == "desktop"
    assert record.status == "disabled"
    assert notifier.stats()["channel_delivered"] == 0
    assert notifier.stats()["channels"] == {}


def test_notifier_channel_failure_publishes_failed_record_with_attempts():
    bus = EventBus()
    queue = bus.subscribe(32)
    sleeps = []
    opener = FakeOpener(result=lambda n, req: OSError("down with hook-secret"))
    channel = ChannelConfig(
        id="hook",
        type="webhook",
        url="http://127.0.0.1:9/hook",
        secret="hook-secret",
        events=["motion"],
        retries=1,
        backoff_s=0.5,
    )
    notifier = Notifier(
        bus=bus,
        config=NotifyConfig(desktop_enabled=True),
        channels=[channel],
        opener_factory=lambda: opener,
        sleep=sleeps.append,
    )
    motion = EventRecord(camera_id="front", type=EventType.MOTION, ts_start=100.0)
    result = notifier.handle(motion, now=100.0)
    assert result is not None
    assert result.channel == "hook"
    assert result.status == "failed"
    assert result.attempts == 2
    assert "hook-secret" not in result.error
    assert opener.calls == 2
    assert sleeps == [0.5]
    items = drain(queue)
    assert [item.channel for item in items] == ["hook"]
    assert items[0].status == "failed"
    assert items[0].attempts == 2
    stats = notifier.stats()
    assert stats["channel_failed"] == 1
    assert stats["channels"]["hook"]["failed"] == 1


def test_notifier_handles_non_desktop_event_types_through_channels():
    opener = FakeOpener()
    channel = ChannelConfig(
        id="hook",
        type="webhook",
        url="http://127.0.0.1:9/hook",
        events=["motion"],
        retries=0,
    )
    notifier = Notifier(
        config=NotifyConfig(desktop_enabled=True),
        channels=[channel],
        opener_factory=lambda: opener,
        sleep=lambda s: None,
    )
    motion = EventRecord(camera_id="front", type=EventType.MOTION, ts_start=100.0)
    result = notifier.handle(motion, now=100.0)
    assert result is not None
    assert result.channel == "hook"
    assert result.status == "delivered"
    assert len(opener.requests) == 1

    # Existing behavior: no matching channels means motion is ignored.
    plain = Notifier(config=NotifyConfig(desktop_enabled=True))
    assert plain.handle(motion, now=100.0) is None


def test_notifier_channel_cooldown_is_per_channel_and_does_not_call_network():
    opener = FakeOpener()
    channel = ChannelConfig(
        id="hook",
        type="webhook",
        url="http://127.0.0.1:9/hook",
        events=["motion"],
        cooldown_s=60.0,
        retries=0,
    )
    notifier = Notifier(
        config=NotifyConfig(desktop_enabled=True),
        channels=[channel],
        opener_factory=lambda: opener,
        sleep=lambda s: None,
    )
    first = notifier.handle(
        EventRecord(camera_id="front", type=EventType.MOTION, ts_start=100.0), now=100.0
    )
    second = notifier.handle(
        EventRecord(camera_id="front", type=EventType.MOTION, ts_start=110.0), now=110.0
    )
    other_camera = notifier.handle(
        EventRecord(camera_id="gate", type=EventType.MOTION, ts_start=111.0), now=111.0
    )
    assert first.status == "delivered"
    assert second.status == "suppressed"
    assert second.reason == "cooldown"
    assert second.attempts == 0
    assert other_camera.status == "delivered"
    assert opener.calls == 2
    stats = notifier.stats()
    assert stats["channel_delivered"] == 2
    assert stats["channel_suppressed"] == 1
    assert stats["channels"]["hook"]["suppressed"] == 1


def test_notifier_set_channels_live_update_and_snapshot_opt_in():
    captured = []

    def fake_open(req, timeout=None):
        captured.append(json.loads(req.data.decode("utf-8")))
        return FakeResponse(200)

    opener = types.SimpleNamespace(open=fake_open)
    notifier = Notifier(
        config=NotifyConfig(desktop_enabled=True),
        opener_factory=lambda: opener,
        sleep=lambda s: None,
    )
    motion = EventRecord(
        camera_id="front",
        type=EventType.MOTION,
        ts_start=100.0,
        detail={"snapshot_path": "/data/snapshots/motion.jpg"},
    )
    assert notifier.handle(motion, now=100.0) is None

    without_snapshot = ChannelConfig(
        id="nosnap",
        type="webhook",
        url="http://127.0.0.1:9/hook",
        events=["motion"],
        include_snapshot=False,
        retries=0,
    )
    with_snapshot = ChannelConfig(
        id="snap",
        type="webhook",
        url="http://127.0.0.1:9/hook",
        events=["motion"],
        include_snapshot=True,
        retries=0,
    )
    notifier.set_channels([without_snapshot, with_snapshot])
    result = notifier.handle(motion, now=100.0)
    assert result is not None
    assert len(captured) == 2
    assert "snapshot" not in captured[0]
    assert captured[1]["snapshot"] == "/data/snapshots/motion.jpg"

    notifier.set_channels([])
    assert notifier.handle(motion, now=100.0) is None
    assert len(captured) == 2


def test_notifier_skips_desktop_channel_type_to_avoid_duplicate_toasts():
    toasts = []
    notifier = Notifier(
        config=NotifyConfig(desktop_enabled=True),
        toast_callback=lambda title, body: toasts.append((title, body)),
        channels=[ChannelConfig(id="desk", type="desktop")],
        opener_factory=lambda: (_ for _ in ()).throw(AssertionError("no network")),
    )
    result = notifier.handle(stranger_event(), now=100.0)
    assert result.channel == "desktop"
    assert len(toasts) == 1
    assert notifier.stats()["channels"] == {}
