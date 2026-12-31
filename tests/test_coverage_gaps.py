"""Targeted tests for remaining line and branch coverage gaps."""

from __future__ import annotations

import json
import os
import socket
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch
from urllib.request import Request, urlopen

from tests.ha_stubs import FakeHass, install
from tests.helpers import CERT, KEY, encode_map_frame, free_port

install()

from cloudless_bots.api import ApiServer
from cloudless_bots.broker import ClientSession, MqttBroker
from cloudless_bots.dns import DnsServer, _forward
from cloudless_bots.dns_rewrite import _apply_adguard
from cloudless_bots.ha_install import _ha_request, _supervisor_request, ensure_config_entry
from cloudless_bots.history import HistoryStore
from cloudless_bots.maps import MapStore, decode_raw, decode_upload
from cloudless_bots.protocol import DreameProtocol
from cloudless_bots.server import main
from cloudless_bots.setup import _api_ok, _dns_a_answer, _dns_check, _tcp_open, build_setup_status
from cloudless_bots.state import StateStore
from cloudless_bots import app_runtime
from custom_components.cloudless_bots import SERVICE_ZONES, async_unload_entry
from homeassistant.config_entries import ConfigEntry


class GapTests(unittest.TestCase):
    def test_api_empty_body_and_unknown_reset(self) -> None:
        store = StateStore()
        store.mark_online("device_1", "1")
        published = []

        def publish(topic, payload, qos):
            message = json.loads(payload.decode())
            published.append(message)
            protocol.handle_publish(
                "/recv/1/",
                json.dumps({"id": message["id"], "data": {"id": message["id"], "result": {"code": 0}}}).encode(),
            )

        protocol = DreameProtocol(store, publish)
        port = free_port()
        api = ApiServer("127.0.0.1", port, store, protocol)
        api.start()
        try:
            sock = socket.create_connection(("127.0.0.1", port), timeout=3)
            sock.sendall(b"POST /start HTTP/1.1\r\nHost: x\r\nContent-Length: 4\r\n\r\n")
            sock.shutdown(socket.SHUT_WR)
            sock.recv(1024)
            sock.close()
            req = Request(f"http://127.0.0.1:{port}/reset_not_real", data=b"{}", method="POST")
            with self.assertRaises(Exception) as raised:
                urlopen(req, timeout=3)
            if hasattr(raised.exception, "close"):
                raised.exception.close()
        finally:
            api.stop()

    def test_broker_stop_ready_and_unknown_packets(self) -> None:
        store = StateStore()
        store.set_identity(model="r2469a")
        broker = MqttBroker("127.0.0.1", free_port(), str(CERT), str(KEY), store)
        broker.stop()
        broker.start()
        client = MagicMock()
        broker._client = client
        broker.stop()
        client.close.assert_called()

        ready = MqttBroker("127.0.0.1", free_port(), str(CERT), str(KEY), store)
        with patch("time.sleep"), patch.object(ready.protocol, "refresh", return_value={}), patch.object(
            ready.protocol, "request_map", return_value={}
        ):
            ready._on_robot_ready()

        raw = MagicMock()
        raw.recv.side_effect = OSError("peek")
        raw.close.side_effect = OSError("close")
        ready._handle_raw(raw, ("127.0.0.1", 1))

        session = ClientSession(MagicMock(), ("127.0.0.1", 1), ready)
        session._dispatch(99, 0, b"")
        ready.stop()

    def test_dns_forward_and_idle_stop(self) -> None:
        DnsServer("127.0.0.1", free_port(), "1.1.1.1", "1.1.1.1").stop()
        with patch("cloudless_bots.dns.socket.socket") as factory:
            udp = MagicMock()
            udp.recvfrom.return_value = (b"answer", ("1.1.1.1", 53))
            factory.return_value = udp
            self.assertEqual(_forward(b"query-bytes", "1.1.1.1"), b"answer")

    def test_dns_rewrite_keeps_matching_rules(self) -> None:
        existing = [{"domain": domain, "answer": "192.168.1.50", "enabled": True} for domain in (
            "*.dreame.tech",
            "dreame.tech",
            "*.iot.dreame.tech",
            "iot.dreame.tech",
            "*.iot.dreame.life",
            "iot.dreame.life",
        )]

        def fake_request(method, path, body=None):
            if path == "/control/rewrite/settings":
                return {"enabled": True}
            if path == "/control/rewrite/list":
                return existing
            raise AssertionError(path)

        with patch("cloudless_bots.dns_rewrite._adguard_request", side_effect=fake_request):
            _apply_adguard("192.168.1.50")

    def test_ha_install_token_and_request_helpers(self) -> None:
        with patch(
            "cloudless_bots.ha_install.integration_status",
            return_value={"installed": True, "configured": False},
        ), patch.dict(os.environ, {}, clear=False):
            os.environ.pop("SUPERVISOR_TOKEN", None)
            result = ensure_config_entry()
        self.assertIn("not ready yet", result["reason"])

        response = MagicMock()
        response.read.return_value = b"{}"
        response.__enter__.return_value = response
        response.__exit__.return_value = False
        with patch.dict(os.environ, {"SUPERVISOR_TOKEN": "token"}), patch(
            "cloudless_bots.ha_install.urlopen", return_value=response
        ):
            self.assertEqual(_ha_request("GET", "/config"), {})
            self.assertEqual(_supervisor_request("GET", "/core/info"), {})

    def test_history_idle_active_and_duplicate_seed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            history = HistoryStore(Path(tmp) / "history.json")
            history.observe({"state_code": 1, "cleaning_time": 1, "cleaned_area": 1, "properties": {}})
            history.observe({"state_code": 1, "cleaning_time": 2, "cleaned_area": 2, "properties": {}})
            history.observe({"state_code": 3, "cleaning_time": 1, "cleaned_area": 1, "properties": {}})
            self.assertIsNotNone(history.snapshot()["active"])
            history.observe({"state_code": 2, "properties": {}}, {"last_complete_clean_time": 10})
            history.observe({"state_code": 2, "properties": {}}, {"last_complete_clean_time": 10})

    def test_map_store_and_decode_edges(self) -> None:
        encoded = encode_map_frame()
        roomless = encode_map_frame(pixels=bytes(12), extra={})
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "9").write_bytes(b"not-a-map")
            (root / "nested").mkdir()
            (root / "nested" / "9").write_bytes(roomless.encode())
            store = MapStore(root)
            store.save_upload("9", json.dumps({"map": encoded}).encode())
            public = store.snapshot()["map"]
            store._decoded = dict(public)
            store._decoded["rooms"] = public["rooms"]
            store.save_upload("live", roomless.encode())
            self.assertTrue(store.current()["rooms"])

            store._decoded = {"rooms": [{"id": 1, "name": "Kitchen"}], "width": 4, "height": 3}
            store._png = b"png"
            with patch.object(store, "_saved_map", return_value=None), patch(
                "cloudless_bots.maps.decode_upload",
                side_effect=[
                    {"rooms": [], "robot": None},
                    {"rooms": [], "robot": None},
                ],
            ):
                store._ingest("live", b"{}")

        self.assertEqual(decode_upload("x", json.dumps({"mapstr": "nope", "map": encoded}).encode())["map_id"], 12)
        self.assertIsNone(decode_upload("x", json.dumps({"mapstr": []}).encode()) or decode_upload("x", b"zzzzzzzz"))
        self.assertIsNone(decode_upload("x", json.dumps([{"map": "!!!!"}]).encode()) or decode_upload("x", b"zzzzzzzz"))
        matched = decode_upload(
            "x",
            json.dumps(
                {
                    "curr_id": 0,
                    "mapstr": [
                        {"id": 4, "map": encode_map_frame(map_id=1)},
                        {"id": 0, "map": encode_map_frame(map_id=2)},
                    ],
                }
            ).encode(),
        )
        self.assertEqual(matched["map_id"], 2)
        missed = decode_upload(
            "x",
            json.dumps(
                {
                    "curr_id": 99,
                    "mapstr": [
                        {"id": 4, "map": encode_map_frame(map_id=1, pixels=bytes(12), extra={})},
                        {"id": 5, "map": encoded},
                    ],
                }
            ).encode(),
        )
        self.assertEqual(missed["map_id"], 12)

        header = bytearray(27)
        struct.pack_into("<HHH", header, 17, 50, 2, 2)
        raw = bytes(header) + bytes(4)
        self.assertIsNotNone(decode_raw(raw))
        listed = decode_raw(raw + b"[1]")
        self.assertEqual(listed["rooms"], [])
        walls = decode_raw(
            raw
            + json.dumps({"vw": {"line": [[1, 2], [0, 0, 1, 1]], "rect": [[1], [0, 0, 2, 2]], "mop": "no"}}).encode()
        )
        self.assertEqual(walls["virtual_walls"], [[0, 0, 1, 1]])
        self.assertEqual(walls["no_go_zones"], [[0, 0, 2, 2]])

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "9").write_bytes(encode_map_frame().encode())
            store = MapStore(root)
            store._decoded = {"rooms": [{"id": 1}], "width": 4, "height": 3, "grid_size": 50}
            store.save_upload("live", roomless.encode())
            self.assertIn("pixels", store._decoded)

    def test_protocol_remaining_branches(self) -> None:
        store = StateStore()
        store.mark_online("device_1", "1")

        def publish_scalar(topic, payload, qos):
            message = json.loads(payload.decode())
            protocol.handle_publish("/recv/1/", json.dumps({"id": message["id"], "result": "ok"}).encode())

        protocol = DreameProtocol(store, publish_scalar)
        with patch("cloudless_bots.protocol.time.sleep"):
            protocol.update_map_data({"vw": {}})
        protocol.save_schedule({"time": "06:00", "map_id": 4})
        protocol.get_properties([{"siid": 2, "piid": 1}])
        protocol.set_properties([{"siid": 2, "piid": 1, "value": 1}])

        published = []
        bare = DreameProtocol(StateStore(), lambda *args: published.append(args))
        bare.handle_publish("/query/1/", json.dumps({"id": 1, "data": {"method": "local.query_time"}}).encode())
        store.mark_online("device_1", "1")
        protocol.handle_publish("/pair/1/", json.dumps({"id": 2, "data": {"method": "dev_start"}}).encode())
        protocol.handle_publish("/status/", json.dumps({"data": {"method": "properties_changed", "params": []}}).encode())
        protocol.handle_publish("/status/1/", json.dumps({"did": "1", "data": {"method": "noop"}}).encode())
        protocol.handle_publish(
            "/status/1/",
            json.dumps({"did": "1", "data": {"method": "_sync.update_vacuum_mapinfo", "params": {}}}).encode(),
        )

        empty = DreameProtocol(StateStore(), lambda *args: None)
        empty.handle_publish("/query/", json.dumps({"id": 1, "data": {"method": "local.query_time"}}).encode())

    def test_setup_dns_health_and_status_edges(self) -> None:
        self.assertFalse(_api_ok(1))
        self.assertFalse(_tcp_open("127.0.0.1", 1))
        port = free_port()
        store = StateStore()
        protocol = DreameProtocol(store, lambda *args: None)
        api = ApiServer("127.0.0.1", port, store, protocol)
        api.start()
        try:
            self.assertTrue(_api_ok(port))
            self.assertTrue(_tcp_open("127.0.0.1", port))
        finally:
            api.stop()

        with patch("cloudless_bots.setup.query_a", return_value="1.1.1.1"), patch(
            "cloudless_bots.setup.resolve_system", return_value="1.1.1.1"
        ):
            detail = _dns_check("1.1.1.1", True, 53, "")
        self.assertTrue(detail["ok"])
        self.assertNotIn("Wi-Fi router", detail["detail"])
        with patch("cloudless_bots.setup.query_a", return_value=None), patch(
            "cloudless_bots.setup.resolve_system", return_value=None
        ):
            detail = _dns_check("1.1.1.1", False, 53, "")
        self.assertNotIn("currently looks up", detail["detail"])

        header = struct.pack("!HHHHHH", 1, 0x8180, 1, 1, 0, 0)
        question = b"\x07example\x03com\x00" + struct.pack("!HH", 1, 1)
        self.assertIsNone(_dns_a_answer(header + question + b"\xc0\x0c\x00\x01"))

        store = StateStore()
        config = {"advertise_host": "127.0.0.1", "mqtt_port": 1, "api_port": 1, "upload_port": 1, "dns_enabled": False}
        with patch(
            "cloudless_bots.setup.integration_status",
            return_value={"available": True, "installed": True, "configured": False, "reason": ""},
        ), patch("cloudless_bots.setup.ensure_config_entry", return_value={"configured": False}):
            status = build_setup_status(config, store, None)
        self.assertFalse(status["ha"]["configured"])

    def test_server_partial_refresh_and_runtime_dns(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            config = {
                "advertise_host": "127.0.0.1",
                "bind": "127.0.0.1",
                "mqtt_port": free_port(),
                "api_host": "127.0.0.1",
                "api_port": free_port(),
                "dns_enabled": False,
                "certfile": str(CERT),
                "keyfile": str(KEY),
                "refresh_seconds": 1,
                "upload_host": "127.0.0.1",
                "upload_port": free_port(),
                "data_dir": tmp,
                "setup_enabled": False,
                "proxy_ports": [],
            }
            config_path = Path(tmp) / "config.json"
            config_path.write_text(json.dumps(config))
            handlers = {}
            ticks = {"n": 0}

            def fake_signal(sig, handler):
                handlers[sig] = handler

            def fake_time():
                ticks["n"] += 1
                return float(ticks["n"])

            def fake_sleep(_seconds):
                if ticks["n"] >= 3:
                    handlers[2]()

            with patch("cloudless_bots.server.signal.signal", side_effect=fake_signal), patch(
                "cloudless_bots.server.time.sleep", side_effect=fake_sleep
            ), patch("cloudless_bots.server.time.time", side_effect=fake_time), patch(
                "cloudless_bots.protocol.DreameProtocol.refresh", return_value={}
            ), patch("cloudless_bots.state.StateStore.snapshot", return_value={"online": True}), patch(
                "cloudless_bots.server.local_control", return_value=True
            ):
                self.assertEqual(main(["--config", str(config_path), "--no-dns"]), 0)

        with tempfile.TemporaryDirectory() as tmp:
            resolv = Path(tmp) / "resolv.conf"
            resolv.write_text("# comment\nnameserver\nnameserver 127.0.0.53\nsearch lan\n")
            with patch("cloudless_bots.app_runtime.Path", side_effect=lambda value: resolv if str(value) == "/etc/resolv.conf" else Path(value)), patch(
                "cloudless_bots.app_runtime.socket.socket"
            ) as factory:
                sock = MagicMock()
                factory.return_value = sock
                self.assertEqual(app_runtime._guess_upstream_dns(), "192.168.1.1")

    def test_unload_skips_missing_services(self) -> None:
        hass = FakeHass()
        hass.data["cloudless_bots"] = {"entry1": object()}
        hass.services.async_register("cloudless_bots", SERVICE_ZONES, lambda call: None)
        self.assertTrue(__import__("asyncio").run(async_unload_entry(hass, ConfigEntry(entry_id="entry1"))))
        self.assertFalse(hass.services.has_service("cloudless_bots", SERVICE_ZONES))


def ssl_error():
    return RuntimeError("tls")


if __name__ == "__main__":
    unittest.main()
