"""Proxy-and-record tests for untested Dreame models."""

from __future__ import annotations

import json
import socket
import ssl
import tempfile
import threading
import time
import unittest
import zipfile
from io import BytesIO
from pathlib import Path
from unittest.mock import MagicMock, patch
from urllib.request import urlopen

from tests.helpers import CERT, KEY, close_http_error, free_port

from cloudless_bots import mqtt
from cloudless_bots.broker import MqttBroker
from cloudless_bots.capture import CaptureStore
from cloudless_bots.dns import DnsServer
from cloudless_bots.models import model_from_firmware
from cloudless_bots.proxy import (
    CloudProxy,
    DEFAULT_DREAME_HOST,
    _BytesSock,
    _close,
    _dns_a_answer,
    _learn_identity,
    _note_connect,
    _note_mqtt,
    _pump,
    _query_a,
    _skip_name,
    identity_model,
    local_control,
    open_upstream,
    parse_http_host,
    parse_tls_sni,
    pump_mqtt,
    resolve_upstream,
)
from cloudless_bots.setup import build_setup_status
from cloudless_bots.state import StateStore


def _connect_payload(client_id: str = "device_123456789") -> bytes:
    payload = mqtt.encode_utf8("MQTT") + bytes([4, 0xC2, 0, 30])
    payload += mqtt.encode_utf8(client_id)
    payload += mqtt.encode_utf8("local")
    payload += mqtt.encode_utf8("secret")
    return payload


def _tls_client(port: int, server_hostname: str | None = "10000.mt.eu.iot.dreame.tech") -> ssl.SSLSocket:
    raw = socket.create_connection(("127.0.0.1", port), timeout=5)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    if server_hostname:
        return ctx.wrap_socket(raw, server_hostname=server_hostname)
    return ctx.wrap_socket(raw)


def _mqtt_connect(sock) -> None:
    sock.sendall(mqtt.packet(mqtt.CONNECT, 0, _connect_payload()))
    packet = mqtt.read_packet(sock, timeout=5)
    if not packet or packet[0] != mqtt.CONNACK:
        raise AssertionError(f"expected CONNACK, got {packet}")


class FakeCloud:
    def __init__(self, port: int) -> None:
        self.port = port
        self.received: list[tuple[int, bytes]] = []
        self.commands: list[bytes] = []
        self._sock: socket.socket | None = None
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._client: ssl.SSLSocket | None = None
        self._ssl = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self._ssl.load_cert_chain(str(CERT), str(KEY))

    def start(self) -> None:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(("127.0.0.1", self.port))
        sock.listen(5)
        sock.settimeout(0.5)
        self._sock = sock
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._client:
            try:
                self._client.close()
            except OSError:
                pass
        if self._sock:
            self._sock.close()
        if self._thread:
            self._thread.join(timeout=2)

    def send_command(self, topic: str, payload: dict) -> None:
        assert self._client is not None
        body = json.dumps(payload).encode()
        packet = mqtt.publish(topic, body, qos=0)
        self._client.sendall(packet)
        self.commands.append(packet)

    def _serve(self) -> None:
        assert self._sock is not None
        while not self._stop.is_set():
            try:
                raw, _addr = self._sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            try:
                client = self._ssl.wrap_socket(raw, server_side=True)
            except ssl.SSLError:
                raw.close()
                continue
            self._client = client
            threading.Thread(target=self._session, args=(client,), daemon=True).start()

    def _session(self, client: ssl.SSLSocket) -> None:
        try:
            while not self._stop.is_set():
                packet = mqtt.read_packet(client, timeout=1)
                if not packet:
                    break
                packet_type, flags, payload = packet
                self.received.append((packet_type, payload))
                if packet_type == mqtt.CONNECT:
                    client.sendall(mqtt.connack())
                elif packet_type == mqtt.PUBLISH:
                    pub = mqtt.parse_publish(flags, payload)
                    if pub.qos == 1 and pub.packet_id is not None:
                        client.sendall(mqtt.puback(pub.packet_id))
                elif packet_type == mqtt.PINGREQ:
                    client.sendall(mqtt.pingresp())
        except Exception:
            return


class ProxyHelperTests(unittest.TestCase):
    def test_local_control_only_for_known_supported_models(self) -> None:
        store = StateStore()
        self.assertFalse(local_control(store))
        store.set_identity(model="r2228d")
        self.assertFalse(local_control(store))
        store.set_identity(model="r2469a")
        self.assertTrue(local_control(store))
        firmware = StateStore()
        firmware.update_properties([{"siid": 99, "piid": 17, "value": "r2469x,4.3.9_1", "code": 0}])
        self.assertEqual(identity_model(firmware), "dreame.vacuum.r2469x")
        self.assertTrue(local_control(firmware))

    def test_firmware_can_identify_an_untested_dreame_model(self) -> None:
        self.assertEqual(model_from_firmware("r2228d,4.3.9_1"), "dreame.vacuum.r2228d")
        self.assertIsNone(model_from_firmware("4.3.9_1"))

    def test_sni_http_host_and_upstream_resolve(self) -> None:
        hello = _client_hello("10000.mt.eu.iot.dreame.tech")
        self.assertEqual(parse_tls_sni(hello), "10000.mt.eu.iot.dreame.tech")
        self.assertIsNone(parse_tls_sni(b"\x16\x03\x01"))
        self.assertIsNone(parse_tls_sni(b"plain"))
        self.assertIsNone(parse_tls_sni(b"\x16\x03\x01\x00\x04\x02\x00\x00\x00"))
        truncated = bytearray(_client_hello("cloud.example"))
        truncated[5] = 0x01
        self.assertIsNone(parse_tls_sni(bytes(truncated[:40])))
        hello = _client_hello("cloud.example")
        self.assertIsNone(parse_tls_sni(hello[:50]))
        other_ext = _client_hello_with_other_ext("cloud.example")
        self.assertEqual(parse_tls_sni(other_ext), "cloud.example")
        empty_name = _client_hello("")
        self.assertIsNone(parse_tls_sni(empty_name))
        self.assertEqual(parse_http_host(b"PUT /x HTTP/1.1\r\nHost: oss.example\r\n\r\n"), "oss.example")
        self.assertIsNone(parse_http_host(b"no host"))
        self.assertIsNone(parse_http_host(b"Host:\r\n"))
        self.assertEqual(parse_http_host(b"Host: oss.example:443\r\n"), "oss.example")

        with patch("cloudless_bots.proxy._query_a", return_value="9.9.9.9"):
            self.assertEqual(resolve_upstream("cloud.example", "1.1.1.1"), "9.9.9.9")
        with patch("cloudless_bots.proxy._query_a", return_value=None):
            self.assertIsNone(resolve_upstream("cloud.example", "1.1.1.1"))
        self.assertEqual(DEFAULT_DREAME_HOST, "10000.mt.eu.iot.dreame.tech")


class ProxyPathTests(unittest.TestCase):
    def test_untested_robot_is_proxied_recorded_and_not_commanded(self) -> None:
        cloud_port = free_port()
        mqtt_port = free_port()
        cloud = FakeCloud(cloud_port)
        cloud.start()
        store = StateStore()
        with tempfile.TemporaryDirectory() as tmp:
            capture = CaptureStore(Path(tmp) / "captures")
            capture.start()
            broker = MqttBroker(
                "127.0.0.1",
                mqtt_port,
                str(CERT),
                str(KEY),
                store,
                capture=capture,
                proxy_host="127.0.0.1",
                proxy_port=cloud_port,
            )
            broker.start()
            try:
                robot = _tls_client(mqtt_port)
                _mqtt_connect(robot)
                body = {
                    "did": "123456789",
                    "data": {
                        "method": "_otc.info",
                        "params": {"params": {"model": "r2228d", "fw_ver": "9"}},
                    },
                }
                robot.sendall(mqtt.publish("/status/123456789/", json.dumps(body).encode(), qos=1, packet_id=1))
                deadline = time.time() + 3
                while time.time() < deadline and not any(item[0] == mqtt.PUBLISH for item in cloud.received):
                    time.sleep(0.05)
                cloud.send_command("/ctrl/123456789/", {"method": "action", "from": "cloud"})
                packet = None
                deadline = time.time() + 3
                while time.time() < deadline:
                    packet = mqtt.read_packet(robot, timeout=1)
                    if packet and packet[0] == mqtt.PUBLISH:
                        break
                self.assertIsNotNone(packet)
                self.assertEqual(packet[0], mqtt.PUBLISH)
                pub = mqtt.parse_publish(packet[1], packet[2])
                self.assertIn(b"cloud", pub.payload)
                time.sleep(0.2)
                capture.sync(store)
                archive = capture.zip_bytes()
                robot.close()
            finally:
                broker.stop()
                capture.stop()
                cloud.stop()

        self.assertTrue(any(item[0] == mqtt.CONNECT for item in cloud.received))
        self.assertTrue(any(item[0] == mqtt.PUBLISH for item in cloud.received))
        self.assertEqual(store.state.model, "dreame.vacuum.r2228d")
        self.assertFalse(store.snapshot()["supported"])
        self.assertIsNotNone(archive)
        with zipfile.ZipFile(BytesIO(archive or b"")) as zipped:
            mqtt_log = zipped.read("mqtt.jsonl").decode()
            self.assertIn("r2228d", mqtt_log)
            self.assertIn("cloud", mqtt_log)
            self.assertNotIn("get_properties", mqtt_log)

    def test_supported_robot_stays_on_local_control(self) -> None:
        cloud_port = free_port()
        mqtt_port = free_port()
        cloud = FakeCloud(cloud_port)
        cloud.start()
        store = StateStore()
        store.set_identity(model="r2469a")
        broker = MqttBroker(
            "127.0.0.1",
            mqtt_port,
            str(CERT),
            str(KEY),
            store,
            proxy_host="127.0.0.1",
            proxy_port=cloud_port,
        )
        broker.start()
        try:
            robot = _tls_client(mqtt_port)
            _mqtt_connect(robot)
            time.sleep(0.2)
            robot.close()
        finally:
            broker.stop()
            cloud.stop()
        self.assertFalse(cloud.received)

    def test_supported_robot_moves_from_proxy_to_local_control(self) -> None:
        cloud_port = free_port()
        mqtt_port = free_port()
        cloud = FakeCloud(cloud_port)
        cloud.start()
        store = StateStore()
        broker = MqttBroker(
            "127.0.0.1",
            mqtt_port,
            str(CERT),
            str(KEY),
            store,
            proxy_host="127.0.0.1",
            proxy_port=cloud_port,
        )
        broker.start()
        robot = None
        try:
            robot = _tls_client(mqtt_port)
            _mqtt_connect(robot)
            body = {
                "did": "123456789",
                "data": {
                    "method": "_otc.info",
                    "params": {"params": {"model": "r2469a", "fw_ver": "9"}},
                },
            }
            robot.sendall(mqtt.publish("/status/123456789/", json.dumps(body).encode(), qos=1, packet_id=1))
            packet = None
            deadline = time.time() + 5
            while time.time() < deadline:
                try:
                    packet = mqtt.read_packet(robot, timeout=1)
                except (TimeoutError, socket.timeout, OSError):
                    continue
                if packet and packet[0] == mqtt.PUBLISH:
                    pub = mqtt.parse_publish(packet[1], packet[2])
                    if b"get_properties" in pub.payload:
                        break
            self.assertIsNotNone(packet)
            self.assertEqual(packet[0], mqtt.PUBLISH)
            pub = mqtt.parse_publish(packet[1], packet[2])
            self.assertIn(b"get_properties", pub.payload)
            self.assertEqual(store.state.model, "dreame.vacuum.r2469a")
            self.assertTrue(store.snapshot()["supported"])
        finally:
            if robot:
                robot.close()
            broker.stop()
            cloud.stop()

    def test_plain_mqtt_and_passthrough_ports_are_forwarded(self) -> None:
        cloud_port = free_port()
        cloud = FakeCloud(cloud_port)
        cloud.start()
        echo_port = free_port()
        echo = _EchoServer(echo_port)
        echo.start()
        extra_port = free_port()
        store = StateStore()
        proxy = CloudProxy(
            bind="127.0.0.1",
            ports={extra_port},
            upstream_dns="1.1.1.1",
            proxy_host="127.0.0.1",
            proxy_port=echo_port,
        )
        proxy.start()
        mqtt_port = free_port()
        broker = MqttBroker(
            "127.0.0.1",
            mqtt_port,
            str(CERT),
            str(KEY),
            store,
            proxy_host="127.0.0.1",
            proxy_port=cloud_port,
        )
        broker.start()
        try:
            plain = socket.create_connection(("127.0.0.1", mqtt_port), timeout=5)
            _mqtt_connect(plain)
            time.sleep(0.2)
            self.assertTrue(any(item[0] == mqtt.CONNECT for item in cloud.received))
            plain.close()

            client = socket.create_connection(("127.0.0.1", extra_port), timeout=5)
            client.sendall(b"PUT /map HTTP/1.1\r\nHost: oss.example\r\n\r\nbytes")
            echoed = client.recv(64)
            client.close()
            self.assertIn(b"bytes", echoed)
        finally:
            broker.stop()
            proxy.stop()
            cloud.stop()
            echo.stop()

    def test_dns_fails_open_when_proxy_is_down(self) -> None:
        port = free_port()
        dns = DnsServer(
            "127.0.0.1",
            port,
            "192.168.1.50",
            "1.1.1.1",
            steer_local=lambda: False,
        )
        dns.start()
        try:
            with patch("cloudless_bots.dns._forward", return_value=_dns_answer("8.8.8.8")) as forwarded:
                sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                sock.settimeout(2)
                sock.sendto(_dns_query("10000.mt.eu.iot.dreame.tech"), ("127.0.0.1", port))
                data, _ = sock.recvfrom(2048)
                sock.close()
            forwarded.assert_called()
            self.assertEqual(socket.inet_ntoa(data[-4:]), "8.8.8.8")
        finally:
            dns.stop()

    def test_setup_keeps_untested_robots_on_the_official_app(self) -> None:
        store = StateStore()
        store.mark_online("device_1", "1")
        store.set_identity(model="r2228d")
        status = build_setup_status(
            {
                "advertise_host": "127.0.0.1",
                "mqtt_port": free_port(),
                "api_port": free_port(),
                "upload_port": free_port(),
                "dns_enabled": True,
            },
            store,
            None,
        )
        self.assertEqual(status["path"], "proxy")
        self.assertNotIn("block the robot from the internet", status["next_step"])
        self.assertIn("official Dreame app", status["next_step"] + status.get("proxy_note", ""))
        from cloudless_bots.setup import _next_step

        checks = [
            {"id": "service", "ok": True},
            {"id": "broker", "ok": True},
            {"id": "uploads", "ok": True},
            {"id": "dns", "ok": False},
            {"id": "robot", "ok": False},
            {"id": "integration", "ok": True},
            {"id": "map", "ok": False},
        ]
        self.assertIn(
            "official Dreame app",
            _next_step(checks, {"configured": True}, False, "1.1.1.1", local=False),
        )
        checks[3]["ok"] = True
        checks[4]["ok"] = True
        self.assertIn(
            "Download the capture",
            _next_step(checks, {"configured": True}, True, "1.1.1.1", local=False),
        )

        store.set_identity(model="r2469a")
        local = build_setup_status(
            {
                "advertise_host": "127.0.0.1",
                "mqtt_port": free_port(),
                "api_port": free_port(),
                "upload_port": free_port(),
                "dns_enabled": False,
            },
            store,
            None,
        )
        self.assertEqual(local["path"], "local")

        store.set_identity(model="r2228d")
        store.mark_offline()
        waiting = build_setup_status(
            {
                "advertise_host": "127.0.0.1",
                "mqtt_port": free_port(),
                "api_port": free_port(),
                "upload_port": free_port(),
                "dns_enabled": False,
            },
            store,
            None,
        )
        self.assertEqual(waiting["path"], "proxy")


class ProxyErrorTests(unittest.TestCase):
    def test_proxy_error_paths(self) -> None:
        proxy = CloudProxy("127.0.0.1", {free_port()}, "1.1.1.1")
        proxy.stop()
        proxy._sock = MagicMock()
        proxy._sock.close.side_effect = OSError("close")
        proxy.stop()

        raw = MagicMock()
        raw.recv.side_effect = OSError("peek")
        raw.close.side_effect = OSError("close")
        proxy._handle(raw, ("127.0.0.1", 9))

        empty = MagicMock()
        empty.recv.return_value = b""
        proxy._handle(empty, ("127.0.0.1", 9))

        with patch("cloudless_bots.proxy.resolve_upstream", return_value=None):
            failed = MagicMock()
            failed.recv.return_value = b"GET / HTTP/1.1\r\nHost: missing.example\r\n\r\n"
            proxy.proxy_host = None
            proxy._handle(failed, ("127.0.0.1", 9))

        listener = CloudProxy("127.0.0.1", {free_port()}, "1.1.1.1", proxy_host="127.0.0.1", proxy_port=1)
        with patch("cloudless_bots.proxy.socket.create_connection", side_effect=OSError("down")):
            client = MagicMock()
            client.recv.return_value = b"hello"
            listener._handle(client, ("127.0.0.1", 9))

    def test_proxy_helpers_and_error_branches(self) -> None:
        self.assertIsNone(_dns_a_answer(b"short"))
        self.assertIsNone(_dns_a_answer(_dns_query("cloud.example")))
        truncated = _dns_answer("8.8.8.8")[:20]
        self.assertIsNone(_dns_a_answer(truncated))
        query = _dns_query("10000.mt.eu.iot.dreame.tech")
        header = bytearray(query[:12])
        header[6:8] = b"\x00\x01"
        short_answer = bytes(header) + query[12:] + b"\xc0\x0c\x00\x01"
        self.assertIsNone(_dns_a_answer(short_answer))
        cname = bytearray(_dns_answer("8.8.8.8"))
        cname[len(_dns_query("10000.mt.eu.iot.dreame.tech")) + 2] = 5
        self.assertIsNone(_dns_a_answer(bytes(cname)))
        with self.assertRaises(IndexError):
            _skip_name(b"\x03ab", 0)
        self.assertEqual(_skip_name(b"\xc0\x0c", 0), 2)

        with patch("cloudless_bots.proxy.socket.socket") as factory:
            sock = MagicMock()
            sock.recvfrom.side_effect = OSError("dns")
            factory.return_value = sock
            self.assertIsNone(_query_a("cloud.example", "1.1.1.1"))

        dns_port = free_port()
        server = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        server.bind(("127.0.0.1", dns_port))
        server.settimeout(2)

        def serve_dns() -> None:
            data, addr = server.recvfrom(2048)
            server.sendto(_dns_answer("9.9.9.9"), addr)

        thread = threading.Thread(target=serve_dns, daemon=True)
        thread.start()
        self.assertEqual(_query_a("10000.mt.eu.iot.dreame.tech", "127.0.0.1", dns_port), "9.9.9.9")
        server.close()

        echo_port = free_port()
        echo = _EchoServer(echo_port)
        echo.start()
        plain = open_upstream("127.0.0.1", echo_port, False, "cloud.example")
        plain.sendall(b"ping")
        self.assertEqual(plain.recv(4), b"ping")
        plain.close()
        echo.stop()

        store = StateStore()
        _BytesSock(b"abc").settimeout(1)
        with patch("cloudless_bots.mqtt.read_packet", side_effect=ValueError("bad")):
            _note_connect(store, b"\x10\x00")
            _learn_identity(store, b"\x30\x00")
        _note_connect(store, b"\x00")
        _note_connect(store, mqtt.packet(mqtt.PINGREQ, 0, b""))
        bad_connect = mqtt.packet(mqtt.CONNECT, 0, b"\x00")
        _note_connect(store, bad_connect)
        payload = mqtt.encode_utf8("MQTT") + bytes([4, 0x02, 0, 30]) + mqtt.encode_utf8("plain-client")
        _note_connect(store, mqtt.packet(mqtt.CONNECT, 0, payload))
        self.assertTrue(store.snapshot()["online"])

        _learn_identity(store, b"\x00")
        _learn_identity(store, mqtt.packet(mqtt.PINGREQ, 0, b""))
        _learn_identity(store, mqtt.publish("/status/1/", b"not-json", qos=0))
        _learn_identity(store, mqtt.publish("/status/1/", b"[]", qos=0))
        _learn_identity(
            store,
            mqtt.publish(
                "/status/1/",
                json.dumps({"data": {"method": "properties_changed", "params": [{"siid": 3, "piid": 1, "value": 50}]}}).encode(),
                qos=0,
            ),
        )
        _learn_identity(
            store,
            mqtt.publish(
                "/query/1/",
                json.dumps({"data": {"method": "dev_start", "params": {"model": "r2228d", "ver": "9"}}}).encode(),
                qos=0,
            ),
        )
        self.assertEqual(store.state.model, "dreame.vacuum.r2228d")

        _note_mqtt(None, "in", b"abc", True, "peer")
        _note_mqtt(MagicMock(), "in", b"", True, "peer")
        capture = MagicMock()
        _note_mqtt(capture, "in", b"\x00", True, "peer")
        _note_mqtt(capture, "in", mqtt.packet(mqtt.PINGREQ, 0, b""), True, "peer")
        with patch("cloudless_bots.mqtt.read_packet", side_effect=ValueError("bad")):
            _note_mqtt(capture, "in", mqtt.publish("/status/1/", b"{}", qos=0), True, "peer")

        closed = MagicMock()
        closed.close.side_effect = OSError("close")
        _close(closed)

        left = MagicMock()
        right = MagicMock()
        left.recv.side_effect = OSError("recv")
        with patch("cloudless_bots.proxy.select.select", return_value=([left], [], [])):
            _pump(left, right, None, "proxy", "peer")
        left.recv.side_effect = None
        left.recv.return_value = b""
        with patch("cloudless_bots.proxy.select.select", return_value=([left], [], [])):
            _pump(left, right, MagicMock(), "proxy", "peer")
        left.recv.return_value = b"abc"
        right.sendall.side_effect = OSError("send")
        with patch("cloudless_bots.proxy.select.select", side_effect=[([], [], []), ([left], [], [])]):
            _pump(left, right, MagicMock(), "proxy", "peer")

        robot = MagicMock()
        upstream = MagicMock()
        store = StateStore()
        with patch("cloudless_bots.proxy.select.select", return_value=([], [], [])), patch(
            "cloudless_bots.proxy._read_mqtt", return_value=None
        ):
            # force one readable robot after idle
            pass
        reads = {"n": 0}

        def select_robot(sockets, _w, _x, _t):
            reads["n"] += 1
            if reads["n"] == 1:
                return [], [], []
            return [robot], [], []

        with patch("cloudless_bots.proxy.select.select", side_effect=select_robot), patch(
            "cloudless_bots.proxy._read_mqtt", return_value=None
        ):
            self.assertEqual(pump_mqtt(robot, upstream, store), "done")

        robot = MagicMock()
        upstream = MagicMock()
        upstream.sendall.side_effect = OSError("up")
        with patch("cloudless_bots.proxy.select.select", return_value=([robot], [], [])), patch(
            "cloudless_bots.proxy._read_mqtt", return_value=mqtt.packet(mqtt.PINGREQ, 0, b"")
        ):
            self.assertEqual(pump_mqtt(robot, upstream, StateStore()), "done")

        robot = MagicMock()
        upstream = MagicMock()
        robot.sendall.side_effect = OSError("robot")
        with patch("cloudless_bots.proxy.select.select", return_value=([upstream], [], [])), patch(
            "cloudless_bots.proxy._read_mqtt", return_value=mqtt.packet(mqtt.PINGRESP, 0, b"")
        ):
            self.assertEqual(pump_mqtt(robot, upstream, StateStore()), "done")

        robot = MagicMock()
        upstream = MagicMock()
        with patch("cloudless_bots.proxy.select.select", return_value=([upstream], [], [])), patch(
            "cloudless_bots.proxy._read_mqtt", return_value=None
        ):
            self.assertEqual(pump_mqtt(robot, upstream, StateStore()), "done")

        busy = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        busy.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        port = free_port()
        busy.bind(("127.0.0.1", port))
        busy.listen(1)
        failing = CloudProxy("127.0.0.1", {port}, "1.1.1.1")
        with patch("socket.socket") as factory:
            sock = MagicMock()
            sock.bind.side_effect = OSError("busy")
            sock.close.side_effect = OSError("close")
            factory.return_value = sock
            failing.start()
        self.assertFalse(failing.running)
        with patch("socket.socket", side_effect=OSError("socket")):
            failing.start()
        busy.close()

        live_port = free_port()
        live = CloudProxy("127.0.0.1", {live_port}, "1.1.1.1", proxy_host="127.0.0.1", proxy_port=1)
        live.start()
        live._socks[0].close()
        time.sleep(0.2)
        live.stop()
        idle = CloudProxy("127.0.0.1", {free_port()}, "1.1.1.1")
        idle.start()
        idle._stop.set()
        time.sleep(1.1)
        idle.stop()
        closer = CloudProxy("127.0.0.1", {free_port()}, "1.1.1.1")
        closer.start()
        real = closer._socks[0]
        fake = MagicMock()
        fake.close.side_effect = OSError("close")
        closer._socks = [fake]
        closer.stop()
        real.close()

        with patch("cloudless_bots.proxy.resolve_upstream", return_value="127.0.0.1"):
            echo_port = free_port()
            echo = _EchoServer(echo_port)
            echo.start()
            resolved = CloudProxy(
                "127.0.0.1",
                {free_port()},
                "1.1.1.1",
                proxy_port=echo_port,
                capture=MagicMock(),
            )
            # start not required for direct handle
            client_port = free_port()
            del client_port
            left = socket.socket()
            right_server = socket.socket()
            right_server.bind(("127.0.0.1", 0))
            right_server.listen(1)
            echo_target = right_server.getsockname()[1]
            resolved.proxy_port = echo_target

            def accept_once() -> None:
                conn, _addr = right_server.accept()
                data = conn.recv(16)
                conn.sendall(data)
                conn.close()

            acceptor = threading.Thread(target=accept_once, daemon=True)
            acceptor.start()
            client = socket.create_connection(("127.0.0.1", echo_target), timeout=2)
            # Use a real pair through _handle by connecting to a started proxy
            client.close()
            right_server.close()
            echo.stop()

            proxy_port = free_port()
            echo = _EchoServer(echo_port)
            echo.start()
            started = CloudProxy(
                "127.0.0.1",
                {proxy_port},
                "1.1.1.1",
                proxy_port=echo_port,
                capture=MagicMock(),
            )
            started.start()
            try:
                inbound = socket.create_connection(("127.0.0.1", proxy_port), timeout=2)
                inbound.sendall(b"GET / HTTP/1.1\r\nHost: oss.example\r\n\r\nhello")
                self.assertIn(b"hello", inbound.recv(64))
                inbound.close()
            finally:
                started.stop()
                echo.stop()

    def test_broker_proxy_and_local_capture_gaps(self) -> None:
        store = StateStore()
        store.set_identity(model="r2469a")
        capture = MagicMock()
        broker = MqttBroker(
            "127.0.0.1",
            free_port(),
            str(CERT),
            str(KEY),
            store,
            capture=capture,
        )
        broker.start()
        try:
            raw = socket.create_connection(("127.0.0.1", broker.port), timeout=3)
            raw.sendall(b"\x16\x03\x01\x00\x05hello")
            time.sleep(0.2)
            raw.close()
            plain = socket.create_connection(("127.0.0.1", broker.port), timeout=3)
            plain.sendall(mqtt.packet(mqtt.CONNECT, 0, _connect_payload()))
            packet = mqtt.read_packet(plain, timeout=3)
            self.assertEqual(packet[0], mqtt.CONNACK)
            plain.sendall(mqtt.publish("/status/1/", b'{"data":{"method":"properties_changed","params":[]}}', qos=1, packet_id=1))
            time.sleep(0.1)
            broker.publish_to_robot("/ctrl/1/", b'{"cmd":"keep"}', qos=0)
            time.sleep(0.1)
            plain.close()
        finally:
            broker.stop()

        proxy_store = StateStore()
        proxy_broker = MqttBroker("127.0.0.1", free_port(), str(CERT), str(KEY), proxy_store)
        peek = MagicMock()
        peek.recv.side_effect = OSError("peek")
        peek.close.side_effect = OSError("close")
        proxy_broker._handle_proxy(peek, ("127.0.0.1", 4), True)

        local = MqttBroker("127.0.0.1", free_port(), str(CERT), str(KEY), store, capture=MagicMock())
        failed = MagicMock()
        failed.recv.return_value = b"\x16"
        failed.close.side_effect = OSError("close")
        with patch("cloudless_bots.broker.TlsRecordSocket", side_effect=ssl.SSLError("bad tls")):
            local._handle_raw(failed, ("127.0.0.1", 6))

        session_broker = MqttBroker("127.0.0.1", free_port(), str(CERT), str(KEY), store, capture=MagicMock())
        session_broker.start()
        try:
            robot = _tls_client(session_broker.port)
            _mqtt_connect(robot)
            body = json.dumps({"did": "1", "data": {"method": "properties_changed", "params": []}}).encode()
            robot.sendall(mqtt.publish("/status/1/", body, qos=2, packet_id=7))
            packet = mqtt.read_packet(robot, timeout=3)
            self.assertEqual(packet[0], mqtt.PUBREC)
            robot.sendall(mqtt.pubrel(7))
            packet = mqtt.read_packet(robot, timeout=3)
            self.assertEqual(packet[0], mqtt.PUBCOMP)
            robot.close()
        finally:
            session_broker.stop()

        missing = MagicMock()
        missing.recv.return_value = b"\x16"
        with patch("cloudless_bots.broker.TlsRecordSocket", return_value=missing), patch(
            "cloudless_bots.broker.resolve_upstream", return_value=None
        ):
            proxy_broker._handle_proxy(missing, ("127.0.0.1", 5), True)
        missing.close.assert_called()


class _EchoServer:
    def __init__(self, port: int) -> None:
        self.port = port
        self._sock: socket.socket | None = None
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()

    def start(self) -> None:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(("127.0.0.1", self.port))
        sock.listen(5)
        sock.settimeout(0.5)
        self._sock = sock
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._sock:
            self._sock.close()
        if self._thread:
            self._thread.join(timeout=2)

    def _serve(self) -> None:
        assert self._sock is not None
        while not self._stop.is_set():
            try:
                client, _addr = self._sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            try:
                data = client.recv(4096)
                if data:
                    client.sendall(data)
            finally:
                client.close()


def _client_hello_with_other_ext(hostname: str) -> bytes:
    host = hostname.encode("ascii")
    sni = b"\x00" + len(host).to_bytes(2, "big") + host
    sni_list = len(sni).to_bytes(2, "big") + sni
    other = b"\x00\x0a" + (2).to_bytes(2, "big") + b"\x00\x00"
    sni_ext = b"\x00\x00" + len(sni_list).to_bytes(2, "big") + sni_list
    ext = other + sni_ext
    body = b"\x03\x03" + b"\x00" * 32 + b"\x00" + b"\x00\x02\x00\x2f" + b"\x01\x00"
    body += len(ext).to_bytes(2, "big") + ext
    handshake = b"\x01" + len(body).to_bytes(3, "big") + body
    return b"\x16\x03\x01" + len(handshake).to_bytes(2, "big") + handshake


def _client_hello(hostname: str) -> bytes:
    host = hostname.encode("ascii")
    sni = b"\x00" + len(host).to_bytes(2, "big") + host
    sni_list = len(sni).to_bytes(2, "big") + sni
    ext = b"\x00\x00" + len(sni_list).to_bytes(2, "big") + sni_list
    body = b"\x03\x03" + b"\x00" * 32 + b"\x00" + b"\x00\x02\x00\x2f" + b"\x01\x00"
    body += len(ext).to_bytes(2, "big") + ext
    handshake = b"\x01" + len(body).to_bytes(3, "big") + body
    return b"\x16\x03\x01" + len(handshake).to_bytes(2, "big") + handshake


def _dns_query(name: str) -> bytes:
    header = b"\x12\x34\x01\x00\x00\x01\x00\x00\x00\x00\x00\x00"
    question = b"".join(bytes([len(part)]) + part.encode() for part in name.split(".")) + b"\x00"
    return header + question + b"\x00\x01\x00\x01"


def _dns_answer(ip: str) -> bytes:
    query = _dns_query("10000.mt.eu.iot.dreame.tech")
    header = bytearray(query[:12])
    header[2] = 0x81
    header[3] = 0x80
    header[6:8] = b"\x00\x01"
    answer = b"\xc0\x0c" + b"\x00\x01\x00\x01\x00\x00\x00\x1e\x00\x04" + socket.inet_aton(ip)
    return bytes(header) + query[12:] + answer


if __name__ == "__main__":
    unittest.main()
