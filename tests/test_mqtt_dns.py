"""MQTT codec and DNS server tests."""

from __future__ import annotations

import socket
import struct
import unittest
from unittest.mock import MagicMock, patch

from tests.helpers import free_port

from cloudless_bots import mqtt
from cloudless_bots.dns import DnsServer, _is_dreame_name, _parse_question


class MqttCodecTests(unittest.TestCase):
    def test_length_and_utf8_errors(self) -> None:
        with self.assertRaises(ValueError):
            mqtt.decode_remaining_length(b"\x00")
        with self.assertRaises(ValueError):
            mqtt.decode_remaining_length(b"\x00\x80\x80\x80\x80")
        encoded = mqtt.encode_remaining_length(128)
        value, offset = mqtt.decode_remaining_length(b"\x00" + encoded)
        self.assertEqual(value, 128)
        self.assertEqual(offset, 1 + len(encoded))
        with self.assertRaises(ValueError):
            mqtt.decode_utf8(b"\x00", 0)
        with self.assertRaises(ValueError):
            mqtt.decode_utf8(b"\x00\x05ab", 0)

    def test_connect_publish_subscribe_errors_and_flags(self) -> None:
        with self.assertRaises(ValueError):
            mqtt.parse_connect(mqtt.encode_utf8("MQIsdp") + bytes([4, 0, 0, 30]) + mqtt.encode_utf8("id"))
        with self.assertRaises(ValueError):
            mqtt.parse_connect(mqtt.encode_utf8("MQTT") + b"\x04")
        with self.assertRaises(ValueError):
            mqtt.parse_connect(mqtt.encode_utf8("MQTT") + bytes([3, 0, 0, 30]) + mqtt.encode_utf8("id"))

        payload = mqtt.encode_utf8("MQTT") + bytes([4, 0xC4, 0, 10])
        payload += mqtt.encode_utf8("device_9")
        payload += mqtt.encode_utf8("will")
        payload += (3).to_bytes(2, "big") + b"bye"
        payload += mqtt.encode_utf8("user")
        payload += (4).to_bytes(2, "big") + b"pass"
        parsed = mqtt.parse_connect(payload)
        self.assertEqual(parsed.username, "user")
        self.assertEqual(parsed.password, b"pass")
        self.assertFalse(parsed.clean_session)

        truncated_will = mqtt.encode_utf8("MQTT") + bytes([4, 0x04, 0, 10]) + mqtt.encode_utf8("id") + mqtt.encode_utf8("w")
        with self.assertRaises(ValueError):
            mqtt.parse_connect(truncated_will)
        truncated_password = mqtt.encode_utf8("MQTT") + bytes([4, 0x40, 0, 10]) + mqtt.encode_utf8("id")
        with self.assertRaises(ValueError):
            mqtt.parse_connect(truncated_password)

        with self.assertRaises(ValueError):
            mqtt.parse_publish(0x02, mqtt.encode_utf8("t"))
        qos0 = mqtt.parse_publish(0x09, mqtt.encode_utf8("topic") + b"hi")
        self.assertEqual(qos0.qos, 0)
        self.assertTrue(qos0.retain)
        self.assertIsNone(qos0.packet_id)
        dup = mqtt.parse_publish(0x0A, mqtt.encode_utf8("topic") + b"\x00\x07payload")
        self.assertTrue(dup.dup)
        self.assertEqual(dup.packet_id, 7)

        with self.assertRaises(ValueError):
            mqtt.parse_subscribe(b"\x00")
        with self.assertRaises(ValueError):
            mqtt.parse_subscribe(b"\x00\x01" + mqtt.encode_utf8("topic"))
        sub = mqtt.parse_subscribe(b"\x00\x02" + mqtt.encode_utf8("a") + b"\x01")
        self.assertEqual(sub.topics, [("a", 1)])

        self.assertTrue(mqtt.connack(True, 1))
        self.assertTrue(mqtt.pubrec(3))
        self.assertTrue(mqtt.pubrel(3))
        self.assertTrue(mqtt.pubcomp(3))
        self.assertTrue(mqtt.pingresp())
        with self.assertRaises(ValueError):
            mqtt.publish("t", b"x", qos=1)
        raw = mqtt.publish("t", b"x", qos=0, retain=True)
        self.assertEqual((raw[0] >> 4) & 0x0F, mqtt.PUBLISH)

    def test_read_packet_edges(self) -> None:
        class Sock:
            def __init__(self, chunks: list[bytes]) -> None:
                self.chunks = list(chunks)
                self.timeout = None

            def settimeout(self, timeout: float) -> None:
                self.timeout = timeout

            def recv(self, _size: int) -> bytes:
                if not self.chunks:
                    return b""
                return self.chunks.pop(0)

        self.assertIsNone(mqtt.read_packet(Sock([]), timeout=1))
        self.assertIsNone(mqtt.read_packet(Sock([b"\x30"])))
        with self.assertRaises(ValueError):
            mqtt.read_packet(Sock([b"\x30", b"\x80", b"\x80", b"\x80", b"\x80"]))
        self.assertIsNone(mqtt.read_packet(Sock([b"\x30", b"\x02", b"a"])))
        packet = mqtt.read_packet(Sock([b"\xc0", b"\x00"]))
        self.assertEqual(packet, (mqtt.PINGREQ, 0, b""))
        packet = mqtt.read_packet(Sock([b"\x30", b"\x80", b"\x01", b"x" * 128]))
        self.assertEqual(len(packet[2]), 128)


class DnsTests(unittest.TestCase):
    def test_name_matching_and_question_parse(self) -> None:
        self.assertTrue(_is_dreame_name("dreame.tech"))
        self.assertTrue(_is_dreame_name("iot.dreame.life."))
        self.assertTrue(_is_dreame_name("foo.iot.dreame.tech"))
        self.assertFalse(_is_dreame_name("example.com"))
        name, qtype, offset = _parse_question(b"\x00" * 12)
        self.assertEqual(name, "")
        self.assertEqual(qtype, 0)
        query = _dns_query("a.dreame.tech", qtype=28)
        parsed, qtype, _ = _parse_question(query)
        self.assertEqual(parsed, "a.dreame.tech")
        self.assertEqual(qtype, 28)

    def test_server_answers_forwards_and_handles_errors(self) -> None:
        port = free_port()
        dns = DnsServer("127.0.0.1", port, "192.168.1.50", "127.0.0.1")
        dns.start()
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.settimeout(2)
            sock.sendto(_dns_query("10000.mt.eu.iot.dreame.tech"), ("127.0.0.1", port))
            data, _ = sock.recvfrom(2048)
            self.assertEqual(socket.inet_ntoa(data[-4:]), "192.168.1.50")

            sock.sendto(b"short", ("127.0.0.1", port))
            sock.settimeout(0.3)
            with self.assertRaises(socket.timeout):
                sock.recvfrom(2048)

            with patch("cloudless_bots.dns._forward", return_value=None):
                sock.settimeout(0.3)
                sock.sendto(_dns_query("example.com"), ("127.0.0.1", port))
                with self.assertRaises(socket.timeout):
                    sock.recvfrom(2048)

            with patch("cloudless_bots.dns._parse_question", side_effect=RuntimeError("bad")):
                sock.sendto(_dns_query("example.com"), ("127.0.0.1", port))
                with self.assertRaises(socket.timeout):
                    sock.recvfrom(2048)
            sock.close()
        finally:
            dns.stop()

        dns.stop()
        broken = DnsServer("127.0.0.1", free_port(), "1.1.1.1", "1.1.1.1")
        broken._sock = MagicMock()
        broken._sock.close.side_effect = OSError("closed")
        broken.stop()

        with patch("cloudless_bots.dns.socket.socket") as factory:
            udp = MagicMock()
            udp.recvfrom.side_effect = OSError("fail")
            factory.return_value = udp
            self.assertIsNone(__import__("cloudless_bots.dns", fromlist=["_forward"])._forward(b"abc", "1.1.1.1"))

        server = DnsServer("127.0.0.1", free_port(), "10.0.0.1", "1.1.1.1")
        self.assertIsNone(server._handle(b"tiny"))
        with patch("cloudless_bots.dns._forward", return_value=b"fwd") as forwarded:
            reply = server._handle(_dns_query("example.com"))
            self.assertEqual(reply, b"fwd")
            forwarded.assert_called_once()
            reply = server._handle(_dns_query("x.dreame.tech", qtype=28))
            self.assertEqual(reply, b"fwd")


def _dns_query(name: str, qtype: int = 1) -> bytes:
    header = struct.pack("!HHHHHH", 0x1234, 0x0100, 1, 0, 0, 0)
    question = b"".join(bytes([len(label)]) + label.encode("ascii") for label in name.split(".")) + b"\x00"
    return header + question + struct.pack("!HH", qtype, 1)


if __name__ == "__main__":
    unittest.main()
