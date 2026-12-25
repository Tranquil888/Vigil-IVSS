"""Real localhost SMTP socket test for the notification SMTP channel."""

from __future__ import annotations

import socket
import threading

import pytest

from vigil.config.models import ChannelConfig
from vigil.notify.channels import SmtpChannel


class MiniSmtpServer(threading.Thread):
    """Small plaintext SMTP server for local integration tests."""

    def __init__(self) -> None:
        super().__init__(daemon=True)
        self._stop_event = threading.Event()
        self._server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._server.bind(("127.0.0.1", 0))
        self._server.listen(2)
        self._server.settimeout(0.2)
        self.port = self._server.getsockname()[1]
        self.messages = []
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

    def _serve_client(self, connection: socket.socket) -> None:
        connection.settimeout(2.0)
        stream = connection.makefile("rwb", buffering=0)

        def send(line: str) -> None:
            stream.write((line + "\r\n").encode("ascii"))

        try:
            send("220 localhost ESMTP")
            data_mode = False
            message = []
            envelope = {"from": "", "to": []}
            while not self._stop_event.is_set():
                line = stream.readline()
                if not line:
                    break
                text = line.decode("utf-8", "replace").rstrip("\r\n")
                if data_mode:
                    if text == ".":
                        data_mode = False
                        self.messages.append(
                            {
                                "from": envelope["from"],
                                "to": list(envelope["to"]),
                                "data": "\n".join(message),
                            }
                        )
                        message = []
                        send("250 OK queued")
                    else:
                        message.append(text[1:] if text.startswith("..") else text)
                    continue
                upper = text.upper()
                if upper.startswith("EHLO") or upper.startswith("HELO"):
                    stream.write(b"250-localhost\r\n250 OK\r\n")
                elif upper.startswith("MAIL FROM:"):
                    envelope["from"] = text.split(":", 1)[1].strip().strip("<>")
                    send("250 OK")
                elif upper.startswith("RCPT TO:"):
                    envelope["to"].append(
                        text.split(":", 1)[1].strip().strip("<>")
                    )
                    send("250 OK")
                elif upper == "DATA":
                    data_mode = True
                    send("354 Start mail input; end with <CRLF>.<CRLF>")
                elif upper == "QUIT":
                    send("221 Bye")
                    break
                elif upper == "RSET":
                    envelope = {"from": "", "to": []}
                    send("250 OK")
                else:
                    send("250 OK")
        except OSError:
            pass
        finally:
            try:
                stream.close()
            except OSError:
                pass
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


def test_smtp_channel_delivers_over_real_local_socket():
    server = MiniSmtpServer()
    server.start()
    try:
        channel = ChannelConfig(
            id="smtp-integration",
            type="smtp",
            smtp_host="127.0.0.1",
            smtp_port=server.port,
            smtp_from="vigil@localhost",
            smtp_to=["operator@localhost"],
            smtp_tls=False,
            smtp_starttls=False,
            timeout_s=5.0,
            retries=0,
        )
        result = SmtpChannel(sleep=lambda _s: None).send(
            channel,
            {"title": "Vigil motion", "body": "Camera front detected motion."},
        )
        assert result.status == "delivered", result
        assert result.attempts == 1
        assert len(server.messages) == 1
        message = server.messages[0]
        assert message["from"] == "vigil@localhost"
        assert message["to"] == ["operator@localhost"]
        assert "Vigil motion" in message["data"]
        assert "Camera front detected motion." in message["data"]
    finally:
        server.stop()
        server.join(timeout=2.0)
