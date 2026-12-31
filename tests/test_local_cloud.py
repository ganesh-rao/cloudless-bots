#!/usr/bin/env python3
"""Tests for the Cloudless Bots local service."""

from __future__ import annotations

import json
import socket
import ssl
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from cloudless_bots import mqtt
from cloudless_bots.api import ApiServer
from cloudless_bots.broker import MqttBroker
from cloudless_bots.dns import _is_dreame_name
from cloudless_bots.dns_rewrite import apply_dns_rewrite, dns_rewrite_status
from cloudless_bots.ha_install import ensure_config_entry, install_integration
from cloudless_bots.history import HistoryStore
from cloudless_bots.maps import MapStore, decode_frame, render_png
from cloudless_bots.protocol import DreameProtocol
from cloudless_bots.schedule import encode_schedule, parse_schedule, upsert_task
from cloudless_bots.setup import SetupServer, build_setup_status, query_a
from cloudless_bots.state import StateStore
from cloudless_bots.uploads import UploadServer


CERT = ROOT / "certs" / "server_chain.pem"
KEY = ROOT / "certs" / "server.key"


def free_port() -> int:
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


class CodecTests(unittest.TestCase):
    def test_remaining_length_roundtrip(self) -> None:
        for size in (0, 1, 127, 128, 16383, 16384):
            encoded = mqtt.encode_remaining_length(size)
            value, offset = mqtt.decode_remaining_length(b"\x00" + encoded)
            self.assertEqual(value, size)
            self.assertEqual(offset, 1 + len(encoded))

    def test_publish_roundtrip(self) -> None:
        raw = mqtt.publish("/ctrl/123/", b'{"id":1}', qos=1, packet_id=9)
        packet_type = (raw[0] >> 4) & 0x0F
        flags = raw[0] & 0x0F
        remaining, offset = mqtt.decode_remaining_length(raw)
        parsed = mqtt.parse_publish(flags, raw[offset : offset + remaining])
        self.assertEqual(packet_type, mqtt.PUBLISH)
        self.assertEqual(parsed.topic, "/ctrl/123/")
        self.assertEqual(parsed.packet_id, 9)
        self.assertEqual(parsed.payload, b'{"id":1}')

    def test_dreame_dns_names(self) -> None:
        self.assertTrue(_is_dreame_name("10000.mt.eu.iot.dreame.tech"))
        self.assertTrue(_is_dreame_name("eu.iot.dreame.tech"))
        self.assertFalse(_is_dreame_name("example.com"))


class FakeRobot:
    def __init__(self, port: int) -> None:
        self.port = port
        self.sock = None
        self.packet_id = 1
        self.received: list[mqtt.PublishPacket] = []
        self._stop = threading.Event()
        self._thread = None

    def connect(self) -> None:
        raw = socket.create_connection(("127.0.0.1", self.port), timeout=5)
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        self.sock = ctx.wrap_socket(raw)
        payload = mqtt.encode_utf8("MQTT") + bytes([4, 0xC2, 0, 30])
        payload += mqtt.encode_utf8("device_123456789")
        payload += mqtt.encode_utf8("local")
        payload += mqtt.encode_utf8("secret")
        self.sock.sendall(mqtt.packet(mqtt.CONNECT, 0, payload))
        packet = mqtt.read_packet(self.sock, timeout=5)
        self.assert_connack(packet)
        self._thread = threading.Thread(target=self._read_loop, daemon=True)
        self._thread.start()

    def assert_connack(self, packet) -> None:
        if not packet or packet[0] != mqtt.CONNACK:
            raise AssertionError(f"expected CONNACK, got {packet}")

    def subscribe(self) -> None:
        payload = (1).to_bytes(2, "big")
        payload += mqtt.encode_utf8("/ctrl/123456789/") + bytes([1])
        payload += mqtt.encode_utf8("/result/123456789/") + bytes([1])
        self.sock.sendall(mqtt.packet(mqtt.SUBSCRIBE, 0x02, payload))

    def publish(self, topic: str, payload: dict, qos: int = 1) -> None:
        body = json.dumps(payload).encode()
        packet_id = None
        if qos:
            packet_id = self.packet_id
            self.packet_id += 1
        self.sock.sendall(mqtt.publish(topic, body, qos=qos, packet_id=packet_id))

    def close(self) -> None:
        self._stop.set()
        if self.sock:
            try:
                self.sock.close()
            except OSError:
                pass
            self.sock = None
        if self._thread:
            self._thread.join(timeout=1)

    def _read_loop(self) -> None:
        while not self._stop.is_set():
            try:
                packet = mqtt.read_packet(self.sock, timeout=0.5)
            except Exception:
                if self._stop.is_set():
                    return
                continue
            if not packet:
                return
            packet_type, flags, payload = packet
            if packet_type == mqtt.PUBLISH:
                pub = mqtt.parse_publish(flags, payload)
                if pub.qos == 1 and pub.packet_id is not None:
                    self.sock.sendall(mqtt.puback(pub.packet_id))
                self.received.append(pub)
                self._auto_reply(pub)

    def _auto_reply(self, pub: mqtt.PublishPacket) -> None:
        if not pub.topic.startswith("/ctrl/"):
            return
        message = json.loads(pub.payload.decode())
        reply = {
            "id": message["id"],
            "did": message["did"],
            "data": {
                "id": message["id"],
                "result": [
                    {"did": message["did"], "siid": 2, "piid": 1, "value": 2, "code": 0},
                    {"did": message["did"], "siid": 3, "piid": 1, "value": 84, "code": 0},
                ],
            },
        }
        self.publish(f"/recv/{message['did']}/model/eu/", reply, qos=1)


class BrokerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.mqtt_port = free_port()
        self.api_port = free_port()
        self.store = StateStore()
        self.store.set_identity(model="r2469a")
        self.broker = MqttBroker("127.0.0.1", self.mqtt_port, str(CERT), str(KEY), self.store)
        self.broker.start()
        self.api = ApiServer("127.0.0.1", self.api_port, self.store, self.broker.protocol)
        self.api.start()
        self.robot = FakeRobot(self.mqtt_port)
        self.robot.connect()
        self.robot.subscribe()
        time.sleep(0.2)

    def tearDown(self) -> None:
        self.robot.close()
        self.api.stop()
        self.broker.stop()

    def test_time_sync_and_status(self) -> None:
        self.robot.publish(
            "/query/123456789/model/eu/",
            {"id": 7, "did": "123456789", "data": {"id": 7, "method": "local.query_time"}},
            qos=1,
        )
        self.robot.publish(
            "/status/123456789/model/eu/",
            {
                "id": 8,
                "did": "123456789",
                "data": {
                    "id": 8,
                    "method": "properties_changed",
                    "params": [
                        {"siid": 2, "piid": 1, "value": 6},
                        {"siid": 3, "piid": 1, "value": 91},
                    ],
                },
            },
            qos=1,
        )
        deadline = time.time() + 3
        while time.time() < deadline:
            if any(item.topic.startswith("/result/") for item in self.robot.received):
                break
            time.sleep(0.05)
        topics = [item.topic for item in self.robot.received]
        self.assertTrue(any(topic.startswith("/result/") for topic in topics))
        with urlopen(f"http://127.0.0.1:{self.api_port}/status", timeout=3) as response:
            status = json.loads(response.read())
        self.assertTrue(status["online"])
        self.assertEqual(status["battery"], 91)
        self.assertEqual(status["activity"], "docked")
        self.assertNotIn("did", status)

    def test_start_command(self) -> None:
        req = Request(f"http://127.0.0.1:{self.api_port}/start", method="POST")
        with urlopen(req, timeout=10) as response:
            payload = json.loads(response.read().decode())
        self.assertTrue(payload["ok"])
        self.assertTrue(any(item.topic.startswith("/ctrl/") for item in self.robot.received))
        with urlopen(f"http://127.0.0.1:{self.api_port}/status", timeout=3) as response:
            status = json.loads(response.read())
        self.assertEqual(status["battery"], 84)


class ProtocolUnitTests(unittest.TestCase):
    def test_query_time_reply(self) -> None:
        published = []
        store = StateStore()
        store.mark_online("device_1", "1")
        protocol = DreameProtocol(store, lambda topic, payload, qos: published.append((topic, payload, qos)))
        protocol.handle_publish(
            "/query/1/model/eu/",
            json.dumps({"id": 3, "did": "1", "data": {"id": 3, "method": "local.query_time"}}).encode(),
        )
        self.assertEqual(published[0][0], "/result/1/")
        body = json.loads(published[0][1])
        self.assertEqual(body["method"], "local.time")

    def test_presigned_url_includes_index(self) -> None:
        published = []
        store = StateStore()
        store.mark_online("device_1", "1")
        protocol = DreameProtocol(
            store,
            lambda topic, payload, qos: published.append((topic, payload, qos)),
            advertise_host="192.168.1.50",
            upload_port=19980,
        )
        protocol.handle_publish(
            "/query/1/model/eu/",
            json.dumps(
                {
                    "id": 9,
                    "did": "1",
                    "data": {"id": 9, "method": "_sync.gen_tmp_presigned_url", "params": {"indexes": [0, 9]}},
                }
            ).encode(),
        )
        body = json.loads(published[0][1])
        urls = body["result"]["urls"]
        self.assertEqual([item["index"] for item in urls], [0, 9])
        self.assertTrue(urls[0]["url"].startswith("http://192.168.1.50:19980/"))
        self.assertEqual(urls[0]["method"], "PUT")


class MapTests(unittest.TestCase):
    def test_decode_and_render(self) -> None:
        import base64
        import struct
        import zlib

        width, height = 4, 3
        header = bytearray(27)
        struct.pack_into("<HH", header, 0, 12, 1)
        header[4] = 73
        struct.pack_into("<hhh", header, 5, 50, 50, 0)
        struct.pack_into("<hhh", header, 11, 0, 0, 0)
        struct.pack_into("<HHH", header, 17, 50, width, height)
        pixels = bytes([1, 1, 2, 0, 1, 31, 2, 0, 0, 2, 2, 0])
        raw = bytes(header) + pixels + b'{"seg_inf":{"1":{"type":4}},"vw":{"line":[[0,0,50,0]],"rect":[[0,0,50,50]],"mop":[]}}'
        encoded = base64.b64encode(zlib.compress(raw)).decode()
        decoded = decode_frame(encoded)
        self.assertIsNotNone(decoded)
        wrapped = {
            "curr_id": 12,
            "mapstr": [
                {"id": 1, "name": "Other", "map": encoded},
                {"id": 0, "name": "Current", "map": encoded},
            ],
        }
        from cloudless_bots.maps import decode_upload
        selected = decode_upload("9", json.dumps(wrapped).encode())
        self.assertEqual(selected["map_id"], 12)
        self.assertEqual(selected["map_name"], "Other")
        self.assertEqual(decoded["width"], 4)
        self.assertEqual(decoded["rooms"][0]["name"], "Kitchen")
        self.assertEqual(decoded["virtual_walls"], [[0, 0, 50, 0]])
        self.assertEqual(decoded["no_go_zones"], [[0, 0, 50, 50]])
        png = render_png(decoded, scale=1)
        self.assertTrue(png.startswith(b"\x89PNG"))

    def test_upload_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            maps = MapStore(Path(tmp))
            port = free_port()
            server = UploadServer("127.0.0.1", port, maps)
            server.start()
            try:
                req = Request(
                    f"http://127.0.0.1:{port}/iot/tmp/000000/ali_dreame/local/1/9",
                    data=b'{"mapstr":[]}',
                    method="PUT",
                )
                with urlopen(req, timeout=3) as response:
                    self.assertEqual(response.read(), b"ok")
                self.assertTrue((Path(tmp) / "ali_dreame" / "local" / "1" / "9").exists())
            finally:
                server.stop()


class ScheduleHistoryTests(unittest.TestCase):
    def test_schedule_roundtrip(self) -> None:
        encoded, saved = upsert_task("", {"time": "09:30", "repeats": "1111100", "enabled": True, "rooms": [1, 5]})
        parsed = parse_schedule(encoded)
        self.assertEqual(len(parsed), 1)
        self.assertEqual(saved["time"], "09:30")
        self.assertEqual(parsed[0]["rooms"], [1, 5])
        self.assertEqual(encode_schedule(parsed), encoded)

    def test_history_records_completed_session(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            history = HistoryStore(Path(tmp) / "history.json")
            history.observe({"state_code": 1, "cleaning_time": 4, "cleaned_area": 2, "properties": {}})
            history.observe({"state_code": 13, "cleaning_time": 12, "cleaned_area": 8, "properties": {}})
            snapshot = history.snapshot({"cleaning_count": 3})
            self.assertEqual(snapshot["cleaning_count"], 3)
            self.assertEqual(len(snapshot["sessions"]), 1)
            self.assertEqual(snapshot["sessions"][0]["cleaned_area"], 8)


class SetupAppTests(unittest.TestCase):
    def test_install_integration_copies_manifest(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            result = install_integration(Path(tmp), ROOT / "custom_components" / "cloudless_bots")
            self.assertTrue(result["installed"])
            self.assertTrue((Path(tmp) / "custom_components" / "cloudless_bots" / "manifest.json").is_file())
            self.assertFalse((Path(tmp) / "custom_components" / "cloudless_bots" / "__pycache__").exists())

    def test_config_entry_starts_before_component_is_listed(self) -> None:
        calls: list[tuple[str, str]] = []

        def fake_request(method: str, path: str, body: dict | None = None):
            calls.append((method, path))
            if path == "/config/config_entries/flow":
                return {"type": "form", "flow_id": "flow1"}
            if path == "/config/config_entries/flow/flow1":
                return {"type": "create_entry"}
            raise AssertionError(path)

        with (
            patch.dict("os.environ", {"SUPERVISOR_TOKEN": "token"}),
            patch(
                "cloudless_bots.ha_install.integration_status",
                return_value={
                    "available": True,
                    "installed": True,
                    "loaded": False,
                    "configured": False,
                    "reason": "Restart Home Assistant once so it can load Cloudless Bots.",
                },
            ),
            patch("cloudless_bots.ha_install._ha_request", side_effect=fake_request),
        ):
            result = ensure_config_entry()
        self.assertTrue(result["configured"])
        self.assertEqual(calls[0], ("POST", "/config/config_entries/flow"))

    def test_setup_status_and_page(self) -> None:
        store = StateStore()
        store.mark_online("device_test")
        config = {
            "advertise_host": "127.0.0.1",
            "mqtt_port": free_port(),
            "api_port": free_port(),
            "upload_port": free_port(),
            "dns_enabled": False,
            "dns_port": 53,
        }
        status = build_setup_status(config, store, None)
        self.assertTrue(status["robot_online"])
        self.assertEqual(status["advertise_host"], "127.0.0.1")
        self.assertTrue(any(item["id"] == "dns" and item["ok"] for item in status["checks"]))

        port = free_port()
        server = SetupServer("127.0.0.1", port, config, store, None)
        server.start()
        try:
            with urlopen(f"http://127.0.0.1:{port}/", timeout=3) as response:
                page = response.read().decode("utf-8")
            self.assertIn("Set up your robot", page)
            self.assertIn("setup/status", page)
            self.assertIn("Point the robot here", page)
            self.assertIn("What to do now", page)
            self.assertIn("block the robot from the internet", page)
            self.assertNotIn("this page can add the DNS rules", page)
            self.assertNotIn("Dnsmasq", page)
            with urlopen(f"http://127.0.0.1:{port}/setup/status", timeout=5) as response:
                payload = json.loads(response.read().decode("utf-8"))
            self.assertIn("checks", payload)
            self.assertIn("next_step", payload)
            self.assertIn("guide", payload)
            self.assertIn("show_address", payload)
            self.assertIn("robot", payload)
            self.assertIn("dns_rewrite", payload)
            self.assertNotIn("did", payload)
        finally:
            server.stop()

    def test_missing_adguard_does_not_offer_rewrite(self) -> None:
        with (
            patch("cloudless_bots.dns_rewrite._adguard_probe", return_value="missing"),
            patch("cloudless_bots.dns_rewrite._query_a", return_value=None),
        ):
            status = dns_rewrite_status("192.168.1.50", dns_enabled=False)
            result = apply_dns_rewrite("192.168.1.50")
        self.assertTrue(status["needed"])
        self.assertFalse(status["can_apply"])
        self.assertEqual(status["provider"], "")
        self.assertIn("already running", status["detail"])
        self.assertIn("*.dreame.tech", status["instructions"])
        self.assertIn("192.168.1.50", status["instructions"])
        self.assertNotIn("Dnsmasq", status["detail"])
        self.assertNotIn("AdGuard Home", status["instructions"])
        self.assertFalse(result["ok"])
        self.assertIn("*.iot.dreame.life", result["instructions"])

    def test_adguard_rewrite_adds_wildcards(self) -> None:
        added: list[dict] = []
        answers = {"value": None}

        def fake_adguard(method: str, path: str, body: dict | None = None):
            if path == "/control/rewrite/list":
                return [
                    {"domain": item["domain"], "answer": item["answer"], "enabled": True}
                    for item in added
                ]
            if path == "/control/rewrite/settings":
                return {"enabled": True}
            if path == "/control/rewrite/add":
                added.append(body or {})
                answers["value"] = "192.168.1.50"
                return {}
            return {}

        with (
            patch("cloudless_bots.dns_rewrite._adguard_request", side_effect=fake_adguard),
            patch("cloudless_bots.dns_rewrite._query_a", side_effect=lambda _name: answers["value"]),
            patch("cloudless_bots.dns_rewrite.time.sleep"),
        ):
            status = dns_rewrite_status("192.168.1.50", dns_enabled=False)
            self.assertTrue(status["can_apply"])
            self.assertIn("Point the robot here", status["detail"])
            result = apply_dns_rewrite("192.168.1.50")
        self.assertTrue(result["ok"])
        domains = {item["domain"] for item in added}
        self.assertIn("*.dreame.tech", domains)
        self.assertIn("*.iot.dreame.life", domains)

    def test_adguard_login_shows_manual_instructions(self) -> None:
        with (
            patch("cloudless_bots.dns_rewrite._adguard_probe", return_value="login"),
            patch("cloudless_bots.dns_rewrite._query_a", return_value=None),
        ):
            status = dns_rewrite_status("192.168.1.50", dns_enabled=False)
            result = apply_dns_rewrite("192.168.1.50")
        self.assertTrue(status["needs_login"])
        self.assertFalse(status["can_apply"])
        self.assertIn("*.dreame.tech", status["instructions"])
        self.assertTrue(result["needs_login"])
        self.assertIn("Filters", result["instructions"])

    def test_map_panel_uses_plain_language(self) -> None:
        panel = (ROOT / "custom_components" / "cloudless_bots" / "frontend" / "cloudless-map-panel.js").read_text(
            encoding="utf-8"
        )
        self.assertIn("Keep out", panel)
        self.assertIn("Don't mop", panel)
        self.assertIn("The map is not ready yet", panel)
        self.assertNotIn("Press Escape", panel)
        self.assertIn("Not connected", panel)
        self.assertIn("No cleans recorded here yet", panel)
        self.assertIn("Cleaning totals appear after the robot connects", panel)

    def test_query_a_reads_local_answer(self) -> None:
        from cloudless_bots.dns import DnsServer

        port = free_port()
        dns = DnsServer("127.0.0.1", port, "192.168.1.50", "1.1.1.1")
        dns.start()
        try:
            self.assertEqual(query_a("10000.mt.eu.iot.dreame.tech", "127.0.0.1", port), "192.168.1.50")
        finally:
            dns.stop()


if __name__ == "__main__":
    unittest.main()
