"""Live integration tests across the local service, robot, and Home Assistant client."""

from __future__ import annotations

import asyncio
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from urllib.request import Request, urlopen

from tests.ha_stubs import FakeHass, install
from tests.helpers import CERT, KEY, ROOT, encode_map_frame, free_port
from tests.test_local_cloud import FakeRobot
from tests.test_proxy import FakeCloud

install()

from cloudless_bots.api import ApiServer
from cloudless_bots.broker import MqttBroker
from cloudless_bots.dns import DnsServer
from cloudless_bots.history import HistoryStore
from cloudless_bots.maps import MapStore
from cloudless_bots.setup import SetupServer, query_a
from cloudless_bots.state import StateStore
from cloudless_bots.uploads import UploadServer
from custom_components.cloudless_bots import async_setup_entry
from custom_components.cloudless_bots.api import CloudlessBotsApi
from custom_components.cloudless_bots.camera import CloudlessMapCamera
from custom_components.cloudless_bots.config_flow import CloudlessBotsConfigFlow
from custom_components.cloudless_bots.coordinator import CloudlessBotsCoordinator
from custom_components.cloudless_bots.vacuum import CloudlessBotsVacuum
from homeassistant.config_entries import ConfigEntry
from homeassistant.components.vacuum import VacuumActivity


def run(coro):
    return asyncio.run(coro)


def wait_until(predicate, timeout: float = 5.0, interval: float = 0.05):
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        last = predicate()
        if last:
            return last
        time.sleep(interval)
    raise AssertionError(f"condition not met: {last!r}")


class LiveStack:
    def __init__(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.mqtt_port = free_port()
        self.api_port = free_port()
        self.upload_port = free_port()
        self.setup_port = free_port()
        self.dns_port = free_port()
        self.advertise = "127.0.0.1"
        self.config = {
            "advertise_host": self.advertise,
            "bind": "127.0.0.1",
            "mqtt_port": self.mqtt_port,
            "api_host": "127.0.0.1",
            "api_port": self.api_port,
            "dns_enabled": True,
            "dns_port": self.dns_port,
            "upstream_dns": "1.1.1.1",
            "certfile": str(CERT),
            "keyfile": str(KEY),
            "upload_host": "127.0.0.1",
            "upload_port": self.upload_port,
            "data_dir": self.tmp.name,
            "setup_enabled": True,
            "setup_host": "127.0.0.1",
            "setup_port": self.setup_port,
        }
        self.store = StateStore()
        self.store.set_identity(model="r2469a")
        self.maps = MapStore(Path(self.tmp.name) / "maps")
        self.history = HistoryStore(Path(self.tmp.name) / "history.json")
        self.broker = MqttBroker(
            "127.0.0.1",
            self.mqtt_port,
            str(CERT),
            str(KEY),
            self.store,
            maps=self.maps,
            advertise_host=self.advertise,
            upload_port=self.upload_port,
        )
        self.api = ApiServer("127.0.0.1", self.api_port, self.store, self.broker.protocol, self.maps, self.history)
        self.uploads = UploadServer("127.0.0.1", self.upload_port, self.maps)
        self.setup = SetupServer("127.0.0.1", self.setup_port, self.config, self.store, self.maps)
        self.dns = DnsServer("127.0.0.1", self.dns_port, self.advertise, "1.1.1.1")
        self.robot: FakeRobot | None = None

    def start(self) -> None:
        self.broker.start()
        self.api.start()
        self.uploads.start()
        self.setup.start()
        self.dns.start()
        wait_until(lambda: self.health())

    def stop(self) -> None:
        if self.robot:
            self.robot.close()
            self.robot = None
        self.dns.stop()
        self.setup.stop()
        self.uploads.stop()
        self.api.stop()
        self.broker.stop()
        self.tmp.cleanup()

    def health(self) -> bool:
        try:
            with urlopen(f"http://127.0.0.1:{self.api_port}/health", timeout=1) as response:
                return json.loads(response.read().decode()).get("ok") is True
        except OSError:
            return False

    def connect_robot(self) -> FakeRobot:
        robot = FakeRobot(self.mqtt_port)
        robot.connect()
        robot.subscribe()
        robot.publish(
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
        )
        self.robot = robot
        wait_until(lambda: CloudlessBotsApi("127.0.0.1", self.api_port).status().get("online"))
        wait_until(
            lambda: CloudlessBotsApi("127.0.0.1", self.api_port).status().get("battery") == 84,
            timeout=8,
        )
        return robot

    def upload_map(self) -> None:
        payload = encode_map_frame().encode()
        req = Request(
            f"http://127.0.0.1:{self.upload_port}/upload/ali_dreame/local/1/9",
            data=payload,
            method="PUT",
        )
        with urlopen(req, timeout=3) as response:
            if response.read() != b"ok":
                raise AssertionError("map upload was rejected")
        wait_until(lambda: CloudlessBotsApi("127.0.0.1", self.api_port).map_info().get("available"))


class SystemIntegrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.stack = LiveStack()
        self.stack.start()

    def tearDown(self) -> None:
        self.stack.stop()

    def test_dns_setup_and_api_come_up_together(self) -> None:
        self.assertEqual(query_a("10000.mt.eu.iot.dreame.tech", "127.0.0.1", self.stack.dns_port), "127.0.0.1")
        with urlopen(f"http://127.0.0.1:{self.stack.setup_port}/setup", timeout=3) as response:
            page = response.read().decode()
        self.assertIn("Set up your robot", page)
        with urlopen(f"http://127.0.0.1:{self.stack.setup_port}/setup/status", timeout=5) as response:
            status = json.loads(response.read().decode())
        checks = {item["id"]: item for item in status["checks"]}
        self.assertTrue(checks["service"]["ok"])
        self.assertTrue(checks["broker"]["ok"])
        self.assertTrue(checks["uploads"]["ok"])
        self.assertFalse(status["robot_online"])
        self.assertIn("What to do now", page)

        api = CloudlessBotsApi("127.0.0.1", self.stack.api_port)
        self.assertFalse(api.status()["online"])
        self.assertIn("sensors", api.catalog())
        self.assertIsNone(api.map_png())

        flow = CloudlessBotsConfigFlow()
        flow.hass = FakeHass()
        result = run(flow.async_step_user({"host": "127.0.0.1", "port": self.stack.api_port}))
        self.assertEqual(result["type"], "create_entry")
        self.assertEqual(result["data"]["port"], self.stack.api_port)

    def test_robot_home_assistant_and_map_round_trip(self) -> None:
        robot = self.stack.connect_robot()
        api = CloudlessBotsApi("127.0.0.1", self.stack.api_port)
        status = api.status()
        self.assertTrue(status["online"])
        self.assertEqual(status["battery"], 84)
        self.assertEqual(status["activity"], "idle")

        hass = FakeHass()
        entry = ConfigEntry({"host": "127.0.0.1", "port": self.stack.api_port})
        self.assertTrue(run(async_setup_entry(hass, entry)))
        coordinator = hass.data["cloudless_bots"][entry.entry_id]
        self.assertIsInstance(coordinator, CloudlessBotsCoordinator)
        self.assertTrue(coordinator.data["online"])
        self.assertEqual(coordinator.data["battery"], status["battery"])
        self.assertIn("sensors", coordinator.catalog)

        vacuum = CloudlessBotsVacuum(coordinator)
        vacuum.hass = hass
        self.assertEqual(vacuum.activity, VacuumActivity.IDLE)
        run(vacuum.async_start())
        wait_until(lambda: any(item.topic.startswith("/ctrl/") for item in robot.received))
        self.assertTrue(any(item.topic.startswith("/ctrl/") for item in robot.received))
        run(coordinator.async_request_refresh())
        self.assertEqual(coordinator.data["battery"], 84)

        self.stack.upload_map()
        run(coordinator.async_request_refresh())
        camera = CloudlessMapCamera(coordinator)
        camera.hass = hass
        image = run(camera.async_camera_image())
        self.assertIsNotNone(image)
        self.assertTrue(image.startswith(b"\x89PNG"))
        self.assertTrue(api.map_info()["available"])

        with urlopen(f"http://127.0.0.1:{self.stack.setup_port}/setup/status", timeout=5) as response:
            setup = json.loads(response.read().decode())
        live = api.status()
        self.assertTrue(setup["robot_online"])
        self.assertEqual(setup["robot"]["battery"], live["battery"])
        self.assertTrue(setup["map_available"])
        checks = {item["id"]: item for item in setup["checks"]}
        self.assertTrue(checks["robot"]["ok"])
        self.assertTrue(checks["map"]["ok"])

    def test_config_flow_fails_when_the_service_is_down(self) -> None:
        self.stack.api.stop()
        flow = CloudlessBotsConfigFlow()
        flow.hass = FakeHass()
        result = run(flow.async_step_user({"host": "127.0.0.1", "port": self.stack.api_port}))
        self.assertEqual(result["type"], "form")
        self.assertEqual(result["errors"]["base"], "cannot_connect")


class ServiceProcessIntegrationTests(unittest.TestCase):
    def test_service_process_serves_dns_robot_setup_and_home_assistant(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mqtt_port = free_port()
            api_port = free_port()
            upload_port = free_port()
            setup_port = free_port()
            dns_port = free_port()
            cloud_port = free_port()
            cloud = FakeCloud(cloud_port)
            cloud.start()
            config = {
                "advertise_host": "127.0.0.1",
                "bind": "127.0.0.1",
                "mqtt_port": mqtt_port,
                "api_host": "127.0.0.1",
                "api_port": api_port,
                "dns_enabled": True,
                "dns_port": dns_port,
                "upstream_dns": "1.1.1.1",
                "certfile": str(CERT),
                "keyfile": str(KEY),
                "refresh_seconds": 30,
                "upload_host": "127.0.0.1",
                "upload_port": upload_port,
                "data_dir": tmp,
                "setup_enabled": True,
                "setup_host": "127.0.0.1",
                "setup_port": setup_port,
                "proxy_host": "127.0.0.1",
                "proxy_port": cloud_port,
                "proxy_ports": [],
            }
            config_path = Path(tmp) / "config.json"
            config_path.write_text(json.dumps(config))
            env = os.environ.copy()
            env["CLOUDLESS_BOTS_LOG"] = "WARNING"
            proc = subprocess.Popen(
                [sys.executable, "-m", "cloudless_bots", "--config", str(config_path)],
                cwd=str(ROOT),
                env=env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            robot = None
            try:
                wait_until(lambda: _health(api_port), timeout=8)
                self.assertEqual(query_a("10000.mt.eu.iot.dreame.tech", "127.0.0.1", dns_port), "127.0.0.1")

                robot = FakeRobot(mqtt_port)
                robot.connect()
                robot.subscribe()
                robot.publish(
                    "/status/123456789/",
                    {
                        "did": "123456789",
                        "data": {
                            "method": "_otc.info",
                            "params": {"params": {"model": "r2469a", "fw_ver": "9"}},
                        },
                    },
                )
                robot.publish(
                    "/status/123456789/model/eu/",
                    {
                        "id": 8,
                        "did": "123456789",
                        "data": {
                            "id": 8,
                            "method": "properties_changed",
                            "params": [
                                {"siid": 2, "piid": 1, "value": 6},
                                {"siid": 3, "piid": 1, "value": 77},
                            ],
                        },
                    },
                )
                api = CloudlessBotsApi("127.0.0.1", api_port)
                wait_until(lambda: api.status().get("online"))
                wait_until(lambda: api.status().get("battery") == 84, timeout=8)

                payload = encode_map_frame().encode()
                req = Request(
                    f"http://127.0.0.1:{upload_port}/upload/ali_dreame/local/1/9",
                    data=payload,
                    method="PUT",
                )
                with urlopen(req, timeout=3) as response:
                    self.assertEqual(response.read(), b"ok")
                wait_until(lambda: api.map_info().get("available"))
                self.assertTrue(api.map_png().startswith(b"\x89PNG"))

                flow = CloudlessBotsConfigFlow()
                flow.hass = FakeHass()
                created = run(flow.async_step_user({"host": "127.0.0.1", "port": api_port}))
                self.assertEqual(created["type"], "create_entry")

                with urlopen(f"http://127.0.0.1:{setup_port}/setup/status", timeout=5) as response:
                    setup = json.loads(response.read().decode())
                self.assertTrue(setup["robot_online"])
                self.assertEqual(setup["robot"]["battery"], api.status()["battery"])
                self.assertTrue(setup["map_available"])
            finally:
                proc.send_signal(signal.SIGTERM)
                try:
                    proc.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=3)
                    if robot:
                        robot.close()
                    cloud.stop()
                    self.fail("service process did not stop after SIGTERM")
                if robot:
                    robot.close()
                cloud.stop()
                self.assertEqual(proc.returncode, 0)


def _health(port: int) -> bool:
    try:
        with urlopen(f"http://127.0.0.1:{port}/health", timeout=1) as response:
            return json.loads(response.read().decode()).get("ok") is True
    except OSError:
        return False


if __name__ == "__main__":
    unittest.main()
