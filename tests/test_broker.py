"""MQTT broker session and packet handling tests."""

from __future__ import annotations

import json
import socket
import ssl
import threading
import time
import unittest
from unittest.mock import MagicMock, patch

from tests.helpers import CERT, KEY, free_port

from cloudless_bots import mqtt
from cloudless_bots.broker import ClientSession, MqttBroker, _did_from_client_id
from cloudless_bots.state import StateStore


class BrokerSessionTests(unittest.TestCase):
    def setUp(self) -> None:
        real_sleep = time.sleep

        def fast_sleep(seconds: float) -> None:
            if seconds >= 1:
                return
            real_sleep(seconds)

        self.sleep_patch = patch("time.sleep", side_effect=fast_sleep)
        self.sleep_patch.start()
        self.port = free_port()
        self.store = StateStore()
        self.store.set_identity(model="r2469a")
        self.broker = MqttBroker("127.0.0.1", self.port, str(CERT), str(KEY), self.store)
        self.broker.start()

    def tearDown(self) -> None:
        self.broker.stop()
        self.sleep_patch.stop()

    def test_tls_failure_and_non_connect(self) -> None:
        raw = socket.create_connection(("127.0.0.1", self.port), timeout=3)
        raw.sendall(b"not-tls")
        raw.close()
        time.sleep(0.1)

        sock = _tls_client(self.port)
        sock.sendall(mqtt.packet(mqtt.PINGREQ, 0, b""))
        sock.close()
        time.sleep(0.1)
        self.assertIsNone(_did_from_client_id("other"))
        self.assertEqual(_did_from_client_id("device_55"), "55")

    def test_session_packets_qos_and_reconnect(self) -> None:
        first = _Robot(self.port, "device_1", keepalive=0)
        first.connect()
        first.drain()
        first.send(mqtt.packet(mqtt.PINGREQ, 0, b""))
        first.expect(mqtt.PINGRESP)
        first.subscribe("/ctrl/1/", qos=2)
        first.expect(mqtt.SUBACK)

        first.publish_qos0("/status/1/", {"id": 1, "did": "1", "data": {"method": "properties_changed", "params": []}})
        first.publish_qos2(
            "/status/1/",
            {"id": 2, "did": "1", "data": {"method": "properties_changed", "params": [{"siid": 3, "piid": 1, "value": 70}]}},
        )
        first.expect(mqtt.PUBREC)
        first.send(mqtt.pubrel(first.last_packet_id))
        first.expect(mqtt.PUBCOMP)
        first.send(mqtt.pubrel(999))
        first.expect(mqtt.PUBCOMP)
        first.send(mqtt.packet(mqtt.PUBACK, 0, (1).to_bytes(2, "big")))
        first.send(mqtt.packet(mqtt.PUBREC, 0, (1).to_bytes(2, "big")))
        first.send(mqtt.packet(mqtt.PUBCOMP, 0, (1).to_bytes(2, "big")))
        first.send(mqtt.packet(mqtt.UNSUBSCRIBE, 0, b"\x00\x01"))
        first.send(mqtt.packet(mqtt.DISCONNECT, 0, b""))
        first.close()
        time.sleep(0.1)

        second = _Robot(self.port, "plain-client", keepalive=30)
        second.connect()
        third = _Robot(self.port, "device_3", keepalive=30)
        third.connect()
        time.sleep(0.1)
        self.broker.publish_to_robot("/ctrl/3/", b"{}", qos=0)
        self.broker._packet_id = 65535
        self.assertEqual(self.broker._next_packet_id(), 1)
        second.close()
        third.close()
        deadline = time.time() + 2
        raised = False
        while time.time() < deadline:
            try:
                self.broker.publish_to_robot("/ctrl/3/", b"{}")
            except (RuntimeError, OSError):
                raised = True
                break
            time.sleep(0.05)
        self.assertTrue(raised)

    def test_ready_refresh_failure_and_stop_errors(self) -> None:
        with patch.object(self.broker.protocol, "refresh", side_effect=RuntimeError("offline")):
            self.broker._on_robot_ready()
        if self.broker._sock is not None:
            self.broker._sock.close()
        sock = MagicMock()
        sock.close.side_effect = OSError("close")
        self.broker._sock = sock
        self.broker.stop()
        self.broker.stop()

        session = ClientSession(MagicMock(), ("127.0.0.1", 1), self.broker)
        session._closed = True
        with self.assertRaises(RuntimeError):
            session.send(b"x")
        session.sock.shutdown.side_effect = OSError("shut")
        session.sock.close.side_effect = OSError("close")
        session.close()

        broker = MqttBroker("127.0.0.1", free_port(), str(CERT), str(KEY), StateStore())
        broker._sock = MagicMock()
        broker._sock.accept.side_effect = OSError("stop")
        broker._serve()


class _Robot:
    def __init__(self, port: int, client_id: str, keepalive: int) -> None:
        self.port = port
        self.client_id = client_id
        self.keepalive = keepalive
        self.sock = None
        self.packet_id = 1
        self.last_packet_id = 0

    def connect(self) -> None:
        self.sock = _tls_client(self.port)
        flags = 0x02
        payload = mqtt.encode_utf8("MQTT") + bytes([4, flags, (self.keepalive >> 8) & 0xFF, self.keepalive & 0xFF])
        payload += mqtt.encode_utf8(self.client_id)
        self.sock.sendall(mqtt.packet(mqtt.CONNECT, 0, payload))
        packet = mqtt.read_packet(self.sock, timeout=3)
        if not packet or packet[0] != mqtt.CONNACK:
            raise AssertionError(packet)

    def subscribe(self, topic: str, qos: int = 1) -> None:
        payload = self.packet_id.to_bytes(2, "big") + mqtt.encode_utf8(topic) + bytes([qos])
        self.packet_id += 1
        self.sock.sendall(mqtt.packet(mqtt.SUBSCRIBE, 0x02, payload))

    def publish_qos0(self, topic: str, payload: dict) -> None:
        self.sock.sendall(mqtt.publish(topic, json.dumps(payload).encode(), qos=0))

    def publish_qos2(self, topic: str, payload: dict) -> None:
        self.last_packet_id = self.packet_id
        self.packet_id += 1
        body = mqtt.encode_utf8(topic) + self.last_packet_id.to_bytes(2, "big") + json.dumps(payload).encode()
        self.sock.sendall(mqtt.packet(mqtt.PUBLISH, 0x04, body))

    def send(self, data: bytes) -> None:
        self.sock.sendall(data)

    def drain(self) -> None:
        self.sock.settimeout(0.2)
        while True:
            try:
                packet = mqtt.read_packet(self.sock, timeout=0.2)
            except Exception:
                return
            if not packet:
                return
            if packet[0] == mqtt.PUBLISH:
                pub = mqtt.parse_publish(packet[1], packet[2])
                if pub.qos == 1 and pub.packet_id is not None:
                    self.sock.sendall(mqtt.puback(pub.packet_id))

    def expect(self, packet_type: int) -> None:
        deadline = time.time() + 3
        while time.time() < deadline:
            packet = mqtt.read_packet(self.sock, timeout=1)
            if packet and packet[0] == packet_type:
                return
            if packet and packet[0] == mqtt.PUBLISH:
                pub = mqtt.parse_publish(packet[1], packet[2])
                if pub.qos == 1 and pub.packet_id is not None:
                    self.sock.sendall(mqtt.puback(pub.packet_id))
                continue
            raise AssertionError(f"expected {packet_type}, got {packet}")
        raise AssertionError(f"expected {packet_type}")

    def close(self) -> None:
        if self.sock:
            self.sock.close()
            self.sock = None


def _tls_client(port: int) -> ssl.SSLSocket:
    raw = socket.create_connection(("127.0.0.1", port), timeout=3)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    return ctx.wrap_socket(raw)


class BrokerTimeoutTests(unittest.TestCase):
    def test_keepalive_timeout_and_read_errors(self) -> None:
        store = StateStore()
        store.set_identity(model="r2469a")
        broker = MqttBroker("127.0.0.1", free_port(), str(CERT), str(KEY), store)
        sock = MagicMock()
        session = ClientSession(sock, ("127.0.0.1", 9), broker)
        connect = mqtt.parse_connect(
            mqtt.encode_utf8("MQTT") + bytes([4, 0x02, 0, 0]) + mqtt.encode_utf8("device_1")
        )
        packets = [
            (mqtt.CONNECT, 0, mqtt.encode_utf8("MQTT") + bytes([4, 0x02, 0, 0]) + mqtt.encode_utf8("device_1")),
            socket.timeout(),
        ]

        def fake_read(_sock, timeout=None):
            item = packets.pop(0)
            if isinstance(item, Exception):
                raise item
            return item

        with patch("cloudless_bots.broker.mqtt.read_packet", side_effect=fake_read), patch(
            "cloudless_bots.broker.mqtt.parse_connect", return_value=connect
        ), patch("time.sleep"):
            session.run()
        self.assertFalse(store.snapshot()["online"])

        session = ClientSession(sock, ("127.0.0.1", 9), broker)
        packets = [
            (mqtt.CONNECT, 0, b"connect"),
            RuntimeError("boom"),
        ]
        with patch("cloudless_bots.broker.mqtt.read_packet", side_effect=fake_read), patch(
            "cloudless_bots.broker.mqtt.parse_connect", return_value=connect
        ), patch("time.sleep"):
            session.run()

        session = ClientSession(sock, ("127.0.0.1", 9), broker)
        packets = [
            (mqtt.CONNECT, 0, b"connect"),
            None,
        ]
        with patch("cloudless_bots.broker.mqtt.read_packet", side_effect=fake_read), patch(
            "cloudless_bots.broker.mqtt.parse_connect", return_value=connect
        ), patch("time.sleep"):
            session.run()

        session = ClientSession(sock, ("127.0.0.1", 9), broker)
        with patch("cloudless_bots.broker.mqtt.read_packet", return_value=None):
            session.run()


if __name__ == "__main__":
    unittest.main()
