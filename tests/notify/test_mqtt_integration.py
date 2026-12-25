"""Real localhost MQTT 3.1.1 socket test for the optional MQTT channel."""

from __future__ import annotations

import json
import socket
import threading

import pytest

paho = pytest.importorskip("paho.mqtt.client")

from vigil.config.models import ChannelConfig  # noqa: E402
from vigil.notify.channels import MqttChannel  # noqa: E402


class MiniMqttBroker(threading.Thread):
    """Tiny MQTT 3.1.1 broker sufficient for CONNECT/PUBLISH/PING/DISCONNECT."""

    def __init__(self) -> None:
        super().__init__(daemon=True)
        self._stop_event = threading.Event()
        self._server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._server.bind(("127.0.0.1", 0))
        self._server.listen(5)
        self._server.settimeout(0.2)
        self.port = self._server.getsockname()[1]
        self.messages = []
        self._lock = threading.Lock()
        self._clients = []

    def run(self) -> None:
        while not self._stop_event.is_set():
            try:
                connection, _address = self._server.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            self._clients.append(connection)
            threading.Thread(
                target=self._serve_client, args=(connection,), daemon=True
            ).start()

    @staticmethod
    def _read_packet(buffer: bytes):
        if len(buffer) < 2:
            return None, buffer
        header = buffer[0]
        multiplier = 1
        value = 0
        index = 1
        while True:
            if index >= len(buffer):
                return None, buffer
            byte = buffer[index]
            index += 1
            value += (byte & 127) * multiplier
            if not (byte & 128):
                break
            multiplier *= 128
            if multiplier > 128 * 128 * 128:
                raise ValueError("invalid MQTT remaining length")
        end = index + value
        if len(buffer) < end:
            return None, buffer
        return (header, buffer[index:end]), buffer[end:]

    def _serve_client(self, connection: socket.socket) -> None:
        connection.settimeout(0.2)
        buffer = b""
        try:
            while not self._stop_event.is_set():
                try:
                    chunk = connection.recv(4096)
                except socket.timeout:
                    continue
                except OSError:
                    break
                if not chunk:
                    break
                buffer += chunk
                while True:
                    packet, buffer = self._read_packet(buffer)
                    if packet is None:
                        break
                    header, payload = packet
                    packet_type = header >> 4
                    qos = (header >> 1) & 3
                    retain = bool(header & 1)
                    if packet_type == 1:  # CONNECT
                        connection.sendall(b"\x20\x02\x00\x00")
                    elif packet_type == 3:  # PUBLISH
                        topic_len = int.from_bytes(payload[:2], "big")
                        topic = payload[2 : 2 + topic_len].decode("utf-8")
                        cursor = 2 + topic_len
                        packet_id = None
                        if qos > 0:
                            packet_id = payload[cursor : cursor + 2]
                            cursor += 2
                        body = payload[cursor:]
                        with self._lock:
                            self.messages.append((topic, body, qos, retain))
                        if qos == 1 and packet_id:
                            connection.sendall(b"\x40\x02" + packet_id)
                    elif packet_type == 8:  # SUBSCRIBE
                        packet_id = payload[:2]
                        connection.sendall(b"\x90\x03" + packet_id + b"\x01")
                    elif packet_type == 12:  # PINGREQ
                        connection.sendall(b"\xd0\x00")
                    elif packet_type == 14:  # DISCONNECT
                        return
        finally:
            try:
                connection.close()
            except OSError:
                pass

    def stop(self) -> None:
        self._stop_event.set()
        try:
            self._server.close()
        except OSError:
            pass
        for connection in self._clients:
            try:
                connection.close()
            except OSError:
                pass


def test_mqtt_channel_publishes_over_real_local_socket():
    broker = MiniMqttBroker()
    broker.start()
    try:
        channel = ChannelConfig(
            id="mqtt-integration",
            type="mqtt",
            mqtt_host="127.0.0.1",
            mqtt_port=broker.port,
            mqtt_username="user",
            mqtt_password="pass",
            mqtt_topic="vigil/events",
            ha_discovery=True,
            timeout_s=5.0,
            retries=0,
        )
        adapter = MqttChannel(sleep=lambda _s: None)
        result = adapter.send(channel, {"event_type": "motion", "camera": "front"})
        assert result.status == "delivered", result
        assert result.attempts == 1
        with broker._lock:
            published = list(broker.messages)
        by_topic = {topic: (body, qos, retain) for topic, body, qos, retain in published}
        event_body, event_qos, event_retain = by_topic["vigil/events"]
        assert event_qos == 1 and event_retain is False
        assert json.loads(event_body)["event_type"] == "motion"
        discovery_body, discovery_qos, discovery_retain = by_topic[
            "homeassistant/sensor/vigil_mqtt-integration/config"
        ]
        assert discovery_qos == 1 and discovery_retain is True
        assert json.loads(discovery_body)["state_topic"] == "vigil/events"

        # Discovery is retained once; later events publish only the event topic.
        second = adapter.send(channel, {"event_type": "known_face"})
        assert second.status == "delivered"
        with broker._lock:
            topics = [topic for topic, _body, _qos, _retain in broker.messages]
        assert topics.count("vigil/events") == 2
        assert topics.count("homeassistant/sensor/vigil_mqtt-integration/config") == 1
    finally:
        broker.stop()
        broker.join(timeout=2.0)
