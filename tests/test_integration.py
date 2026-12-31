"""Home Assistant integration tests using local stubs."""

from __future__ import annotations

import asyncio
import json
import unittest
from io import BytesIO
from unittest.mock import patch
from urllib.error import HTTPError, URLError

from tests.ha_stubs import FakeHass, install
from tests.helpers import ROOT, free_port

install()

from custom_components.cloudless_bots.api import CloudlessBotsApi, _api_error
from custom_components.cloudless_bots.binary_sensor import (
    DreameChargingSensor,
    DreameProblemSensor,
    async_setup_entry as setup_binary,
)
from custom_components.cloudless_bots.button import CloudlessBotsButton, async_setup_entry as setup_button
from custom_components.cloudless_bots.camera import CloudlessMapCamera, async_setup_entry as setup_camera
from custom_components.cloudless_bots.config_flow import CloudlessBotsConfigFlow
from custom_components.cloudless_bots.coordinator import CloudlessBotsCoordinator
from custom_components.cloudless_bots.entity import CloudlessBotsEntity
from custom_components.cloudless_bots.number import CloudlessBotsNumber, async_setup_entry as setup_number
from custom_components.cloudless_bots.select import CloudlessBotsSelect, async_setup_entry as setup_select
from custom_components.cloudless_bots.sensor import (
    CloudlessBotsSensor,
    CloudlessHistorySensor,
    CloudlessScheduleSensor,
    async_setup_entry as setup_sensor,
)
from custom_components.cloudless_bots.switch import CloudlessBotsSwitch, async_setup_entry as setup_switch
from custom_components.cloudless_bots.vacuum import CloudlessBotsVacuum, async_setup_entry as setup_vacuum
from custom_components.cloudless_bots import (
    async_setup_entry,
    async_unload_entry,
    _async_register_panel,
    _coordinator,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.components.vacuum import VacuumActivity


def run(coro):
    return asyncio.run(coro)


class FakeApi:
    def __init__(self) -> None:
        self.calls: list[tuple] = []
        self.status_payload = {
            "online": True,
            "activity": "docked",
            "fan_speed": "Standard",
            "model": "dreame.vacuum.r2469a",
            "firmware": "1.0",
            "state": "charging",
            "battery": 80,
            "error_code": 0,
            "charging_status": 1,
            "cleaning_mode_name": "Sweeping",
            "water_volume_name": "Medium",
            "wetness_level": 10,
            "rooms": [{"id": 1, "name": "Kitchen"}, {"id": 2}],
            "properties": {"4.4": 1, "4.11": 1, "7.1": 20, "28.1": None},
            "auto_switch": {"AutoDry": 1},
            "ai_detection": 3,
            "schedules": [{"id": 1}],
            "history": {"cleaning_count": 4, "sessions": [{"id": 1}], "last_cleaning_time": 1},
            "map": {"map": {"map_id": 1, "width": 2, "height": 2, "rooms": [{"id": 1}]}},
            "volume": 20,
        }
        self.catalog_payload = {
            "sensors": [
                {"key": "battery", "name": "Battery", "unit": "%", "device_class": "battery", "icon": "mdi:battery"},
                {"key": "firmware", "name": "Firmware", "entity_category": "diagnostic"},
                {"key": "state", "name": "State"},
            ],
            "switches": [
                {"key": "resume_cleaning", "name": "Resume Cleaning", "property": "4.11"},
                {"key": "auto_drying", "name": "Auto Drying", "auto_switch": "AutoDry"},
                {"key": "ai_obstacle_detection", "name": "AI Obstacle", "ai_bit": 2},
                {"key": "unknown", "name": "Unknown"},
            ],
            "selects": [
                {"key": "suction_level", "name": "Suction Level", "property": "4.4", "options": {0: "Quiet", 1: "Standard"}}
            ],
            "numbers": [
                {"key": "volume", "name": "Volume", "property": "7.1", "min": 0, "max": 100, "step": 1},
                {"key": "wetness_level", "name": "Mop Wetness", "property": "28.1"},
            ],
            "buttons": [
                {"key": "locate", "name": "Locate", "action": "locate"},
                {"key": "reset_filter", "name": "Reset Filter", "action": "reset_filter"},
            ],
        }

    def status(self):
        return dict(self.status_payload)

    def catalog(self):
        return dict(self.catalog_payload)

    def map_png(self):
        return b"png"

    def start(self):
        self.calls.append(("start",))

    def pause(self):
        self.calls.append(("pause",))

    def stop(self):
        self.calls.append(("stop",))

    def dock(self):
        self.calls.append(("dock",))

    def locate(self):
        self.calls.append(("locate",))

    def set_fan_speed(self, speed):
        self.calls.append(("fan", speed))

    def set_property(self, siid, piid, value):
        self.calls.append(("property", siid, piid, value))

    def set_auto_switch(self, key, value):
        self.calls.append(("auto", key, value))

    def set_ai(self, bit, enabled):
        self.calls.append(("ai", bit, enabled))

    def command(self, path, payload=None):
        self.calls.append(("command", path, payload))

    def clean_rooms(self, rooms, repeats=1):
        self.calls.append(("rooms", rooms, repeats))


class IntegrationSetupTests(unittest.TestCase):
    def test_setup_services_panel_and_unload(self) -> None:
        hass = FakeHass()
        entry = ConfigEntry({"host": "127.0.0.1", "port": 8787})
        api = FakeApi()
        with patch("custom_components.cloudless_bots.CloudlessBotsApi", return_value=api), patch(
            "custom_components.cloudless_bots.CloudlessBotsCoordinator"
        ) as coord_cls:
            coordinator = CloudlessBotsCoordinator(hass, api)
            coordinator.catalog = api.catalog()
            coordinator.data = api.status()
            coord_cls.return_value = coordinator
            self.assertTrue(run(async_setup_entry(hass, entry)))
            self.assertTrue(run(async_setup_entry(hass, ConfigEntry({"host": "127.0.0.1", "port": 8787}, "entry2"))))

        hass.http.error = RuntimeError("already registered")
        run(_async_register_panel(hass))
        hass.http.error = RuntimeError("disk full")
        with self.assertRaises(RuntimeError):
            run(_async_register_panel(hass))
        hass.http.error = None

        run(hass.services.async_call("cloudless_bots", "set_restricted_zones", {"walls": [], "zones": []}))
        run(hass.services.async_call("cloudless_bots", "merge_rooms", {"rooms": [1, 2]}))
        run(hass.services.async_call("cloudless_bots", "split_room", {"room": 1, "line": [0, 0, 1, 1]}))
        run(hass.services.async_call("cloudless_bots", "rename_room", {"room": 1, "name": "Office", "type": 12}))
        run(hass.services.async_call("cloudless_bots", "rename_room", {"room": 1}))
        run(hass.services.async_call("cloudless_bots", "save_schedule", {"time": "08:00"}))
        run(hass.services.async_call("cloudless_bots", "delete_schedule", {"id": 1}))

        hass.config_entries.unload_ok = False
        self.assertFalse(run(async_unload_entry(hass, entry)))
        hass.config_entries.unload_ok = True
        self.assertTrue(run(async_unload_entry(hass, entry)))
        self.assertTrue(run(async_unload_entry(hass, ConfigEntry({"host": "127.0.0.1", "port": 8787}, "entry2"))))
        with self.assertRaises(RuntimeError):
            _coordinator(hass)
        with self.assertRaises(RuntimeError):
            _coordinator(FakeHass())

        empty = FakeHass()
        empty.data["cloudless_bots"] = {}
        with self.assertRaises(RuntimeError):
            _coordinator(empty)


class IntegrationApiClientTests(unittest.TestCase):
    def test_http_client_success_and_errors(self) -> None:
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        import threading

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args):
                return

            def do_GET(self):
                if self.path == "/map.png":
                    if getattr(self.server, "missing_map", False):
                        self.send_response(404)
                        self.end_headers()
                        return
                    if getattr(self.server, "map_error", False):
                        self.send_response(500)
                        self.end_headers()
                        self.wfile.write(b"nope")
                        return
                    body = b"png"
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                body = json.dumps({"ok": True, "path": self.path}).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self):
                length = int(self.headers.get("Content-Length") or 0)
                self.rfile.read(length)
                if self.path == "/fail":
                    payload = json.dumps({"error": "nope"}).encode()
                    self.send_response(503)
                    self.send_header("Content-Length", str(len(payload)))
                    self.end_headers()
                    self.wfile.write(payload)
                    return
                if self.path == "/bad":
                    self.send_response(500)
                    self.end_headers()
                    self.wfile.write(b"not-json")
                    return
                body = json.dumps({"ok": True}).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        port = free_port()
        httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        try:
            api = CloudlessBotsApi("127.0.0.1", port)
            self.assertTrue(api.status()["ok"])
            self.assertTrue(api.catalog()["ok"])
            self.assertTrue(api.map_info()["ok"])
            self.assertEqual(api.map_png(), b"png")
            httpd.missing_map = True
            self.assertIsNone(api.map_png())
            httpd.missing_map = False
            httpd.map_error = True
            with self.assertRaises(ConnectionError):
                api.map_png()
            httpd.map_error = False
            for method in (
                api.start,
                api.pause,
                api.stop,
                api.dock,
                api.locate,
                api.refresh,
            ):
                self.assertTrue(method()["ok"])
            self.assertTrue(api.set_fan_speed("Quiet")["ok"])
            self.assertTrue(api.set_property(4, 4, 1)["ok"])
            self.assertTrue(api.set_auto_switch("AutoDry", 1)["ok"])
            self.assertTrue(api.set_ai(1, True)["ok"])
            self.assertTrue(api.command("/wash")["ok"])
            self.assertTrue(api.clean_rooms([1])["ok"])
            with self.assertRaises(ConnectionError):
                api.command("/fail")
            with self.assertRaises(ConnectionError):
                api.command("/bad")
        finally:
            httpd.shutdown()
            httpd.server_close()

        api = CloudlessBotsApi("127.0.0.1", 1)
        with self.assertRaises(ConnectionError):
            api.status()
        with self.assertRaises(ConnectionError):
            api.map_png()
        self.assertIsInstance(_api_error(URLError("x")), ConnectionError)
        err = HTTPError("http://x", 500, "x", hdrs=None, fp=None)
        self.assertIsInstance(_api_error(err), ConnectionError)
        err.close()

    def test_http_client_closes_error_responses(self) -> None:
        api = CloudlessBotsApi("127.0.0.1", 1)
        missing = HTTPError("http://x/map.png", 404, "missing", hdrs=None, fp=BytesIO(b""))
        with patch("custom_components.cloudless_bots.api.urlopen", side_effect=missing):
            self.assertIsNone(api.map_png())
        self.assertTrue(missing.closed)

        broken_map = HTTPError("http://x/map.png", 500, "broken", hdrs=None, fp=BytesIO(b"nope"))
        with patch("custom_components.cloudless_bots.api.urlopen", side_effect=broken_map):
            with self.assertRaises(ConnectionError):
                api.map_png()
        self.assertTrue(broken_map.closed)

        failed = HTTPError("http://x/fail", 503, "nope", hdrs=None, fp=BytesIO(b'{"error":"nope"}'))
        with patch("custom_components.cloudless_bots.api.urlopen", side_effect=failed):
            with self.assertRaises(ConnectionError):
                api.command("/fail")
        self.assertTrue(failed.closed)


class EntityTests(unittest.TestCase):
    def setUp(self) -> None:
        self.hass = FakeHass()
        self.api = FakeApi()
        self.coordinator = CloudlessBotsCoordinator(self.hass, self.api)
        self.coordinator.catalog = self.api.catalog()
        self.coordinator.data = self.api.status()
        self.hass.data["cloudless_bots"] = {"entry1": self.coordinator}
        self.entry = ConfigEntry({"host": "127.0.0.1", "port": 1})

    def test_platforms_and_entity_branches(self) -> None:
        added = []

        def add(entities):
            added.extend(entities)

        run(setup_vacuum(self.hass, self.entry, add))
        run(setup_sensor(self.hass, self.entry, add))
        run(setup_binary(self.hass, self.entry, add))
        run(setup_switch(self.hass, self.entry, add))
        run(setup_select(self.hass, self.entry, add))
        run(setup_number(self.hass, self.entry, add))
        run(setup_button(self.hass, self.entry, add))
        run(setup_camera(self.hass, self.entry, add))
        self.assertTrue(added)

        vacuum = CloudlessBotsVacuum(self.coordinator)
        self.assertEqual(vacuum.activity, VacuumActivity.DOCKED)
        self.coordinator.data["activity"] = "mystery"
        self.assertEqual(vacuum.activity, VacuumActivity.IDLE)
        self.assertEqual(vacuum.fan_speed, "Standard")
        self.assertIn("rooms", vacuum.extra_state_attributes)
        segments = run(vacuum.async_get_segments())
        self.assertEqual(segments[1].name, "Room 2")
        run(vacuum.async_clean_segments(["1"]))
        run(vacuum.async_start())
        run(vacuum.async_pause())
        run(vacuum.async_stop())
        run(vacuum.async_return_to_base())
        run(vacuum.async_locate())
        run(vacuum.async_set_fan_speed("Turbo"))
        run(vacuum.async_send_command("clean_rooms", {"rooms": [1], "repeats": 2}))
        run(vacuum.async_send_command("app_segment_clean", {"segments": [2]}))
        run(vacuum.async_send_command("wash"))
        run(vacuum.async_send_command("unknown", ["x"]))
        self.coordinator.data = None
        self.assertFalse(vacuum.available)
        self.assertEqual(vacuum.status, {})
        self.coordinator.data = self.api.status()
        self.assertEqual(vacuum.device_info["model"], "dreame.vacuum.r2469a")
        self.coordinator.data["model"] = None
        self.assertEqual(CloudlessBotsEntity(self.coordinator, "x", "X").device_info["model"], "L10s Ultra Gen 2")

        battery = CloudlessBotsSensor(self.coordinator, "battery", "Battery", "%", "battery", "mdi:battery")
        self.assertEqual(battery.native_value, 80)
        firmware = CloudlessBotsSensor(self.coordinator, "firmware", "Firmware", None, None, None, "diagnostic")
        self.assertEqual(firmware.native_value, "1.0")
        schedule = CloudlessScheduleSensor(self.coordinator)
        self.assertEqual(schedule.native_value, 1)
        self.assertEqual(len(schedule.extra_state_attributes["schedules"]), 1)
        history = CloudlessHistorySensor(self.coordinator)
        self.assertEqual(history.native_value, 4)
        self.coordinator.data["history"] = {"sessions": [{}, {}]}
        self.assertEqual(history.native_value, 2)
        self.assertIn("sessions", history.extra_state_attributes)

        charging = DreameChargingSensor(self.coordinator)
        self.assertTrue(charging.is_on)
        self.coordinator.data["charging_status"] = 0
        self.coordinator.data["state"] = "idle"
        self.assertFalse(charging.is_on)
        problem = DreameProblemSensor(self.coordinator)
        self.assertFalse(problem.is_on)
        self.coordinator.data["error_code"] = 12
        self.assertTrue(problem.is_on)

        prop = CloudlessBotsSwitch(self.coordinator, {"key": "resume_cleaning", "name": "Resume", "property": "4.11"})
        self.assertTrue(prop.available)
        self.assertTrue(prop.is_on)
        run(prop.async_turn_off())
        run(prop.async_turn_on())
        auto = CloudlessBotsSwitch(self.coordinator, {"key": "auto_drying", "name": "Auto", "auto_switch": "AutoDry"})
        self.assertTrue(auto.is_on)
        run(auto.async_turn_on())
        ai = CloudlessBotsSwitch(self.coordinator, {"key": "ai", "name": "AI", "ai_bit": 2})
        self.assertTrue(ai.is_on)
        run(ai.async_turn_off())
        self.coordinator.data["ai_detection"] = None
        self.assertIsNone(ai.is_on)
        self.assertFalse(ai.available)
        unknown = CloudlessBotsSwitch(self.coordinator, {"key": "unknown", "name": "Unknown"})
        self.assertIsNone(unknown._current())
        self.assertIsNone(unknown.is_on)
        self.coordinator.data["properties"]["4.11"] = True
        self.assertTrue(prop.is_on)
        self.coordinator.data["properties"]["4.11"] = "yes"
        self.assertTrue(prop.is_on)
        self.coordinator.data = None
        self.assertFalse(prop.available)
        run(unknown._set(1))
        self.coordinator.data = self.api.status()

        select = CloudlessBotsSelect(
            self.coordinator,
            {"key": "suction_level", "name": "Suction", "property": "4.4", "options": {0: "Quiet", 1: "Standard"}},
        )
        self.assertTrue(select.available)
        self.assertEqual(select.current_option, "Standard")
        self.coordinator.data["properties"]["4.4"] = 9
        self.assertEqual(select.current_option, "9")
        self.coordinator.data["properties"]["4.4"] = "bad"
        self.assertEqual(select.current_option, "bad")
        self.coordinator.data["properties"]["4.4"] = None
        self.assertIsNone(select.current_option)
        self.assertFalse(select.available)
        run(select.async_select_option("missing"))
        self.coordinator.data["properties"]["4.4"] = 1
        run(select.async_select_option("Quiet"))
        self.coordinator.data = None
        self.assertFalse(select.available)
        self.coordinator.data = self.api.status()

        number = CloudlessBotsNumber(self.coordinator, {"key": "volume", "name": "Volume", "property": "7.1"})
        self.assertEqual(number.native_value, 20.0)
        run(number.async_set_native_value(15))
        wet = CloudlessBotsNumber(self.coordinator, {"key": "wetness_level", "name": "Wet", "property": "28.1"})
        self.assertEqual(wet.native_value, 10.0)
        self.coordinator.data["wetness_level"] = None
        self.coordinator.data["properties"]["28.1"] = None
        self.assertIsNone(wet.native_value)
        self.assertFalse(wet.available)
        self.coordinator.data = None
        self.assertFalse(number.available)
        self.coordinator.data = self.api.status()

        locate = CloudlessBotsButton(self.coordinator, {"key": "locate", "name": "Locate", "action": "locate"})
        reset = CloudlessBotsButton(self.coordinator, {"key": "reset_filter", "name": "Reset", "action": "reset_filter"})
        run(locate.async_press())
        run(reset.async_press())

        camera = CloudlessMapCamera(self.coordinator)
        self.assertTrue(camera.available)
        self.assertEqual(camera.extra_state_attributes["map_id"], 1)
        self.assertEqual(run(camera.async_camera_image()), b"png")
        self.coordinator.data = {"online": True}
        self.assertEqual(camera.extra_state_attributes["rooms"], [])
        self.coordinator.data = None
        self.assertFalse(camera.available)

        self.coordinator.catalog = {}
        run(self.coordinator._async_update_data())
        run(self.coordinator._async_update_data())


class ConfigFlowTests(unittest.TestCase):
    def test_user_step_success_and_errors(self) -> None:
        flow = CloudlessBotsConfigFlow()
        flow.hass = FakeHass()
        form = run(flow.async_step_user())
        self.assertEqual(form["type"], "form")
        with patch("custom_components.cloudless_bots.config_flow.CloudlessBotsApi") as api_cls:
            api_cls.return_value.status.side_effect = RuntimeError("down")
            form = run(flow.async_step_user({"host": "127.0.0.1", "port": 8787}))
        self.assertEqual(form["errors"]["base"], "cannot_connect")
        with patch("custom_components.cloudless_bots.config_flow.CloudlessBotsApi") as api_cls:
            api_cls.return_value.status.return_value = {"ok": True}
            result = run(flow.async_step_user({"host": "127.0.0.1", "port": 8787}))
        self.assertEqual(result["type"], "create_entry")
        flow._abort_unique = True
        with patch("custom_components.cloudless_bots.config_flow.CloudlessBotsApi") as api_cls:
            api_cls.return_value.status.return_value = {"ok": True}
            with self.assertRaises(RuntimeError):
                run(flow.async_step_user({"host": "127.0.0.1", "port": 8787}))


if __name__ == "__main__":
    unittest.main()
