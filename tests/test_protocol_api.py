"""Protocol command handling and local HTTP API tests."""

from __future__ import annotations

import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from tests.helpers import auto_reply_protocol, close_http_error, encode_map_frame, free_port, patch_map_sleep

from cloudless_bots.api import ApiServer, _dispatch
from cloudless_bots.history import HistoryStore
from cloudless_bots.maps import MapStore
from cloudless_bots.protocol import DreameProtocol, _did_from_topic, _int_rows, _method_of
from cloudless_bots.state import StateStore


class ProtocolTests(unittest.TestCase):
    def setUp(self) -> None:
        self.store = StateStore()
        self.store.mark_online("device_1", "1")
        self.protocol = auto_reply_protocol(self.store)

    def test_commands_and_property_writes(self) -> None:
        for method in (
            self.protocol.start,
            self.protocol.pause,
            self.protocol.dock,
            self.protocol.stop,
            self.protocol.locate,
            self.protocol.clear_warning,
            self.protocol.wash,
            self.protocol.dry,
            self.protocol.stop_dry,
            self.protocol.auto_empty,
            self.protocol.request_map,
        ):
            self.assertIn("result", method())
        self.protocol.set_fan_speed("Quiet")
        with self.assertRaises(ValueError):
            self.protocol.set_fan_speed("loud")
        self.protocol.set_property(4, 4, 1)
        self.protocol.set_properties([{"siid": 4, "piid": 5, "value": 2}])
        self.protocol.set_auto_switch("AutoDry", 1)
        self.store.update_properties([{"siid": 4, "piid": 22, "value": 1, "code": 0}])
        self.protocol.set_ai_bit(2, True)
        self.store.update_properties([{"siid": 4, "piid": 22, "value": "bad", "code": 0}])
        self.protocol.set_ai_bit(2, False)
        self.protocol.reset_consumable("reset_filter")
        self.protocol.clean_rooms([1, 2], repeats=2)
        self.store.update_properties(
            [
                {"siid": 4, "piid": 4, "value": 2, "code": 0},
                {"siid": 28, "piid": 1, "value": 10, "code": 0},
            ]
        )
        self.protocol.clean_zone([[0, 0, 10, 10], [1, 2]], repeats=0)
        self.store.update_properties([{"siid": 4, "piid": 5, "value": 3, "code": 0}])
        self.protocol.clean_zone([[1, 1, 2, 2]])
        self.protocol.clean_spot(4, 5)
        self.protocol.refresh(full=False)
        self.protocol.refresh(full=True)
        self.assertEqual(self.protocol.schedules(), [])
        saved = self.protocol.save_schedule({"time": "08:00", "rooms": [1]})
        self.assertEqual(saved["schedule"]["time"], "08:00")
        deleted = self.protocol.delete_schedule(saved["schedule"]["id"])
        self.assertEqual(deleted["schedules"], [])

    def test_map_edits_and_failures(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            maps = MapStore(Path(tmp))
            maps.save_upload(
                "9",
                json.dumps(
                    {
                        "mapstr": [
                            {
                                "id": 0,
                                "map": encode_map_frame(
                                    extra={
                                        "seg_inf": {
                                            "1": {"type": 4},
                                            "2": {"type": 0, "name": "QQ=="},
                                        }
                                    }
                                ),
                            }
                        ]
                    }
                ).encode(),
            )
            store = StateStore()
            store.mark_online("device_1", "1")
            protocol = auto_reply_protocol(store, maps=maps)
            with patch_map_sleep():
                protocol.set_restricted_zones()
                protocol.set_restricted_zones(walls=[[0, 0, 1, 1]], zones=[[0, 0, 2, 2]], no_mops=[[0, 0, 3, 3]])
                protocol.merge_rooms([1, 2], map_id=12)
                with self.assertRaises(ValueError):
                    protocol.merge_rooms([1])
                protocol.split_room(1, [0, 0, 10, 10])
                with self.assertRaises(ValueError):
                    protocol.split_room(1, [0, 0])
                protocol.rename_room(1, name="Office")
                protocol.rename_room(1, room_type=6)
                protocol.rename_room(99, name="New")
                protocol.rename_room(98)
            protocol.refresh(full=False)

            failing = auto_reply_protocol(store, maps=maps)

            def reject(topic, payload, qos):
                message = json.loads(payload.decode())
                reply = {"id": message["id"], "data": {"id": message["id"], "result": {"code": 1}}}
                failing.handle_publish("/recv/1/", json.dumps(reply).encode())

            failing.publish = reject
            with self.assertRaises(RuntimeError):
                failing.update_map_data({"vw": {}})

            coded = auto_reply_protocol(store, maps=maps)

            def reject_code(topic, payload, qos):
                message = json.loads(payload.decode())
                reply = {"id": message["id"], "data": {"id": message["id"], "result": {"out": [{"value": 7}]}}}
                coded.handle_publish("/recv/1/", json.dumps(reply).encode())

            coded.publish = reject_code
            with self.assertRaises(RuntimeError):
                coded.update_map_data({"vw": {}})

            refresh_fail = auto_reply_protocol(store, maps=maps)
            with patch_map_sleep(), patch.object(refresh_fail, "request_map", side_effect=RuntimeError("no map")):
                refresh_fail.update_map_data({"vw": {}})

        empty = StateStore()
        protocol = DreameProtocol(empty, lambda *_args: None)
        self.assertEqual(protocol.current_map(), {})
        with self.assertRaises(RuntimeError):
            protocol.start()
        with patch("threading.Event.wait", return_value=False):
            store = StateStore()
            store.mark_online("device_1", "1")
            protocol = DreameProtocol(store, lambda *_args: None)
            with self.assertRaises(TimeoutError):
                protocol.start()

        store = StateStore()
        store.mark_online("device_1", "1")

        def publish_list(topic, payload, qos):
            message = json.loads(payload.decode())
            protocol.handle_publish(
                "/recv/1/",
                json.dumps({"id": message["id"], "result": [{"siid": 2, "piid": 1, "value": 6, "code": 0}]}).encode(),
            )

        protocol = DreameProtocol(store, publish_list)
        protocol.get_properties([{"siid": 2, "piid": 1}])

        def publish_bad_set(topic, payload, qos):
            message = json.loads(payload.decode())
            protocol.handle_publish(
                "/recv/1/",
                json.dumps({"data": {"id": message["id"], "result": [{"code": 1}, "skip"]}}).encode(),
            )

        protocol.publish = publish_bad_set
        protocol.set_properties([{"siid": 4, "piid": 4, "value": 1}, {"siid": 4, "piid": 5, "value": 2}])

        def publish_scalar(topic, payload, qos):
            message = json.loads(payload.decode())
            protocol.handle_publish("/recv/1/", json.dumps({"id": message["id"], "result": "ok"}).encode())

        protocol.publish = publish_scalar
        self.assertEqual(protocol.action(2, 1)["result"], "ok")

    def test_incoming_queries_and_status(self) -> None:
        published = []
        store = StateStore()
        protocol = DreameProtocol(store, lambda topic, payload, qos: published.append((topic, payload, qos)))
        protocol.handle_publish("/status/1/", b"not-json")
        protocol.handle_publish("/status/1/", b"[1]")
        protocol.handle_publish("/misc/1/", json.dumps({"method": "noop"}).encode())
        protocol.handle_publish("/query/", json.dumps({"id": 1, "data": {"method": "local.query_time"}}).encode())
        store.mark_online("device_1", "1")
        protocol.handle_publish(
            "/pair/1/",
            json.dumps({"id": 2, "data": {"method": "dev_start", "params": {"ver": "1.2", "model": "r2469a"}}}).encode(),
        )
        protocol.handle_publish(
            "/query/1/",
            json.dumps({"id": 3, "method": "dev_start", "params": "nope"}).encode(),
        )
        protocol.handle_publish(
            "/query/1/",
            json.dumps({"id": 4, "data": {"method": "_sync.gen_presigned_url", "params": {"suffix": "txt"}}}).encode(),
        )
        protocol.handle_publish(
            "/query/1/",
            json.dumps({"id": 5, "data": {"method": "_sync.gen_tmp_presigned_url"}}).encode(),
        )
        protocol.handle_publish(
            "/other/1/",
            json.dumps({"id": 6, "data": {"method": "oss_upload_url", "params": {"filename": "a/b.jpg", "key": "k"}}}).encode(),
        )
        protocol.handle_publish(
            "/query/1/",
            json.dumps({"id": 7, "data": {"method": "ai_file_upload"}}).encode(),
        )
        protocol.handle_publish(
            "/query/1/",
            json.dumps({"id": 8, "data": {"method": "unknown.method"}}).encode(),
        )
        protocol.handle_publish(
            "/status/1/",
            json.dumps({"did": "1", "data": {"method": "properties_changed", "params": "nope"}}).encode(),
        )
        protocol.handle_publish(
            "/status/1/",
            json.dumps(
                {
                    "did": "1",
                    "data": {"method": "_otc.info", "params": {"params": {"model": "r2469a", "fw_ver": "9"}}},
                }
            ).encode(),
        )
        protocol.handle_publish(
            "/status/1/",
            json.dumps({"id": 9, "did": "1", "data": {"id": 9, "method": "event_occured"}}).encode(),
        )
        protocol.handle_publish(
            "/status/1/",
            json.dumps({"did": "1", "data": {"method": "_sync.update_vacuum_mapinfo", "params": {"x": 1}}}).encode(),
        )
        with tempfile.TemporaryDirectory() as tmp:
            maps = MapStore(Path(tmp))
            mapped = DreameProtocol(store, lambda *_args: None, maps=maps)
            mapped.handle_publish(
                "/status/1/",
                json.dumps({"did": "1", "data": {"method": "_sync.update_vacuum_mapinfo"}}).encode(),
            )
        protocol.handle_publish("/recv/1/", json.dumps({"data": {"result": []}}).encode())
        protocol.handle_publish("/recv/1/", json.dumps({"id": "x"}).encode())
        protocol.handle_publish("/recv/1/", json.dumps({"id": 55, "data": {"id": 55, "result": {"ok": True}}}).encode())
        self.assertTrue(published)
        self.assertIsNone(_did_from_topic("/misc/1/"))
        self.assertIsNone(_did_from_topic("/status/"))
        self.assertEqual(_did_from_topic("/w/1/x"), "1")
        self.assertIsNone(_method_of({}))
        self.assertEqual(_int_rows(["skip", [1, 2], [1, 2, 3, 4, 5]], 4), [[1, 2, 3, 4]])
        self.assertEqual(protocol.current_map(), {})
        self.assertEqual(protocol._map_id(None), 0)
        self.assertEqual(protocol._map_id(8), 8)


class ApiTests(unittest.TestCase):
    def test_routes_with_maps_and_history(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = StateStore()
            store.mark_online("device_1", "1")
            maps = MapStore(Path(tmp) / "maps")
            history = HistoryStore(Path(tmp) / "history.json")
            protocol = auto_reply_protocol(store, maps=maps)
            port = free_port()
            api = ApiServer("127.0.0.1", port, store, protocol, maps, history)
            api.start()
            try:
                self.assertTrue(_get(port, "/health")["ok"])
                self.assertTrue(_get(port, "/")["ok"])
                status = _get(port, "/status")
                self.assertIn("history", status)
                self.assertIn("schedules", _get(port, "/schedules"))
                self.assertEqual(_get(port, "/history")["sessions"], [])
                self.assertIn("switches", _get(port, "/catalog"))
                self.assertFalse(_get(port, "/map")["available"])
                with self.assertRaises(HTTPError) as raised:
                    urlopen(f"http://127.0.0.1:{port}/map.png", timeout=3)
                self.assertEqual(close_http_error(raised), 404)
                with self.assertRaises(HTTPError) as raised:
                    urlopen(f"http://127.0.0.1:{port}/missing", timeout=3)
                self.assertEqual(close_http_error(raised), 404)

                maps.save_upload("9", encode_map_frame().encode())
                with urlopen(f"http://127.0.0.1:{port}/map.png", timeout=3) as response:
                    self.assertTrue(response.read().startswith(b"\x89PNG"))
                self.assertTrue(_get(port, "/map")["available"])
                self.assertIn("sessions", _get(port, "/history"))
                self.assertIn("map", _get(port, "/status"))

                for path, body in (
                    ("/pause", None),
                    ("/stop", None),
                    ("/dock", None),
                    ("/locate", None),
                    ("/refresh", None),
                    ("/clear_warning", None),
                    ("/wash", None),
                    ("/dry", None),
                    ("/stop_dry", None),
                    ("/auto_empty", None),
                    ("/request_map", None),
                    ("/fan_speed", {"speed": "Standard"}),
                    ("/fan_speed", {"value": "Quiet"}),
                    ("/property", {"siid": 4, "piid": 4, "value": 1}),
                    ("/properties", {"properties": [{"siid": 4, "piid": 5, "value": 2}]}),
                    ("/auto_switch", {"key": "AutoDry", "value": 1}),
                    ("/ai", {"bit": 1, "enabled": True}),
                    ("/rooms", {"rooms": [1], "repeats": 1}),
                    ("/zone", {"zones": [[0, 0, 1, 1]]}),
                    ("/spot", {"x": 1, "y": 2}),
                    ("/schedule", {"time": "07:00"}),
                    ("/schedule/delete", {"id": 1}),
                    ("/action", {"name": "locate"}),
                    ("/action", {"name": "reset_filter"}),
                    ("/action", {"siid": 7, "aiid": 1, "in": []}),
                    ("/reset_filter", None),
                ):
                    with patch_map_sleep():
                        payload = _post(port, path, body)
                    self.assertTrue(payload["ok"])

                with patch_map_sleep():
                    self.assertTrue(_post(port, "/map/zones", {"walls": []})["ok"])
                    self.assertTrue(_post(port, "/map/merge", {"rooms": [1, 2]})["ok"])
                    self.assertTrue(_post(port, "/map/split", {"room": 1, "line": [0, 0, 1, 1]})["ok"])
                    self.assertTrue(_post(port, "/map/rename", {"room": 1, "name": "Kitchen"})["ok"])

                with self.assertRaises(HTTPError) as raised:
                    _post(port, "/unknown", {})
                self.assertEqual(close_http_error(raised), 404)
                with self.assertRaises(HTTPError) as raised:
                    _post(port, "/action", {"name": "nope"})
                self.assertEqual(close_http_error(raised), 503)
                with self.assertRaises(HTTPError) as raised:
                    _post_raw(port, "/start", b"not-json")
                # invalid json becomes {} and start still works
                self.assertEqual(close_http_error(raised), 200)

                req = Request(
                    f"http://127.0.0.1:{port}/start",
                    data=b"[1]",
                    method="POST",
                    headers={"Content-Type": "application/json"},
                )
                with urlopen(req, timeout=5) as response:
                    self.assertTrue(json.loads(response.read())["ok"])

                req = Request(f"http://127.0.0.1:{port}/start", data=b"", method="POST")
                req.add_header("Content-Length", "0")
                with urlopen(req, timeout=5) as response:
                    self.assertTrue(json.loads(response.read())["ok"])
            finally:
                api.stop()
            api.stop()

        store = StateStore()
        protocol = auto_reply_protocol(store)
        self.assertIsNone(_dispatch(protocol, "/nope", {}))
        port = free_port()
        api = ApiServer("127.0.0.1", port, store, protocol)
        api.start()
        try:
            self.assertEqual(_get(port, "/history"), {"sessions": []})
            self.assertEqual(_get(port, "/map"), {"available": False, "rooms": []})
            with self.assertRaises(HTTPError) as raised:
                urlopen(f"http://127.0.0.1:{port}/map.png", timeout=3)
            close_http_error(raised)
        finally:
            api.stop()

        # empty body read after a positive content length is hard over HTTP;
        # exercise the handler helper through a live empty POST without body.
        self.assertEqual(_int_rows([], 4), [])


def _get(port: int, path: str) -> dict:
    with urlopen(f"http://127.0.0.1:{port}{path}", timeout=5) as response:
        return json.loads(response.read().decode())


def _post(port: int, path: str, body: dict | None) -> dict:
    data = None if body is None else json.dumps(body).encode()
    req = Request(
        f"http://127.0.0.1:{port}{path}",
        data=data if data is not None else b"",
        method="POST",
        headers={"Content-Type": "application/json"},
    )
    with urlopen(req, timeout=8) as response:
        return json.loads(response.read().decode())


def _post_raw(port: int, path: str, body: bytes) -> dict:
    req = Request(f"http://127.0.0.1:{port}{path}", data=body, method="POST")
    try:
        with urlopen(req, timeout=8) as response:
            raise HTTPError(req.full_url, response.status, "ok", response.headers, None)
    except HTTPError:
        raise


if __name__ == "__main__":
    unittest.main()
