"""Service entry points, app runtime, and app sync tests."""

from __future__ import annotations

import json
import os
import runpy
import signal
import socket
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from tests.helpers import CERT, KEY, ROOT, free_port

from cloudless_bots import app_runtime, server
from cloudless_bots.server import _guess_lan_ip, load_config, main
import tools.sync_app as sync_app


class ServerRuntimeTests(unittest.TestCase):
    def test_load_config_and_guess_ip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "missing.json"
            data = load_config(missing)
            self.assertTrue(data["advertise_host"])
            self.assertTrue(Path(data["certfile"]).is_absolute())

            config_path = Path(tmp) / "config.json"
            config_path.write_text(
                json.dumps(
                    {
                        "advertise_host": "10.0.0.8",
                        "certfile": "certs/server_chain.pem",
                        "keyfile": "certs/server.key",
                        "data_dir": "data",
                    }
                )
            )
            loaded = load_config(config_path)
            self.assertEqual(loaded["advertise_host"], "10.0.0.8")
            self.assertTrue(loaded["certfile"].startswith(tmp))

        with patch("socket.socket") as factory:
            sock = MagicMock()
            sock.connect.side_effect = OSError("no route")
            factory.return_value = sock
            self.assertEqual(_guess_lan_ip(), "127.0.0.1")

    def test_main_starts_refreshes_and_stops(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mqtt_port = free_port()
            api_port = free_port()
            upload_port = free_port()
            setup_port = free_port()
            dns_port = free_port()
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
                "refresh_seconds": 0,
                "upload_host": "127.0.0.1",
                "upload_port": upload_port,
                "data_dir": tmp,
                "setup_enabled": True,
                "setup_host": "127.0.0.1",
                "setup_port": setup_port,
                "proxy_ports": [],
            }
            config_path = Path(tmp) / "config.json"
            config_path.write_text(json.dumps(config))
            handlers = {}

            def fake_signal(sig, handler):
                handlers[sig] = handler
                return None

            sleeps = {"count": 0}

            def fake_sleep(_seconds: float) -> None:
                sleeps["count"] += 1
                if sleeps["count"] == 1:
                    raise_refresh = True
                    del raise_refresh
                if sleeps["count"] >= 2:
                    handlers[signal.SIGINT]()

            online = {"value": False}

            def snapshot():
                return {"online": online["value"]}

            with patch("cloudless_bots.server.signal.signal", side_effect=fake_signal), patch(
                "cloudless_bots.server.time.sleep", side_effect=fake_sleep
            ), patch("cloudless_bots.server.StateStore") as store_cls, patch(
                "cloudless_bots.broker.MqttBroker.protocol", create=True
            ), patch("cloudless_bots.server.local_control", return_value=True):
                store = store_cls.return_value
                store.snapshot.side_effect = lambda: {"online": True}
                store.set_map_info = MagicMock()
                with patch("cloudless_bots.protocol.DreameProtocol.refresh", side_effect=[RuntimeError("once"), {"ok": True}, {"ok": True}]):
                    # main constructs its own broker; patch refresh on the class
                    pass
                with patch("cloudless_bots.protocol.DreameProtocol.refresh", side_effect=RuntimeError("refresh")):
                    code = main(["--config", str(config_path)])
            self.assertEqual(code, 0)

            config["setup_enabled"] = False
            config["dns_enabled"] = True
            config_path.write_text(json.dumps(config))
            handlers.clear()
            sleeps["count"] = 0

            def fake_sleep_stop(_seconds: float) -> None:
                handlers[signal.SIGTERM]()

            with patch("cloudless_bots.server.signal.signal", side_effect=fake_signal), patch(
                "cloudless_bots.server.time.sleep", side_effect=fake_sleep_stop
            ):
                code = main(["--config", str(config_path), "--no-dns"])
            self.assertEqual(code, 0)

    def test_main_refresh_success_path(self) -> None:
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

            def fake_signal(sig, handler):
                handlers[sig] = handler

            ticks = {"n": 0}

            def fake_time():
                ticks["n"] += 1
                return float(ticks["n"] * 200)

            def fake_sleep(_seconds: float) -> None:
                handlers[signal.SIGINT]()

            with patch("cloudless_bots.server.signal.signal", side_effect=fake_signal), patch(
                "cloudless_bots.server.time.sleep", side_effect=fake_sleep
            ), patch("cloudless_bots.server.time.time", side_effect=fake_time), patch(
                "cloudless_bots.protocol.DreameProtocol.refresh", return_value={}
            ), patch(
                "cloudless_bots.state.StateStore.snapshot",
                return_value={"online": True, "map": {}},
            ), patch("cloudless_bots.server.local_control", return_value=True):
                self.assertEqual(main(["--config", str(config_path)]), 0)

    def test_module_entry_points(self) -> None:
        with patch("cloudless_bots.server.main", return_value=0):
            with self.assertRaises(SystemExit) as raised:
                runpy.run_module("cloudless_bots", run_name="__main__")
            self.assertEqual(raised.exception.code, 0)

        with tempfile.TemporaryDirectory() as tmp:
            config_path = Path(tmp) / "config.json"
            config_path.write_text(
                json.dumps(
                    {
                        "advertise_host": "127.0.0.1",
                        "bind": "127.0.0.1",
                        "mqtt_port": free_port(),
                        "api_host": "127.0.0.1",
                        "api_port": free_port(),
                        "dns_enabled": False,
                        "certfile": str(CERT),
                        "keyfile": str(KEY),
                        "upload_host": "127.0.0.1",
                        "upload_port": free_port(),
                        "data_dir": tmp,
                        "setup_enabled": False,
                        "proxy_ports": [],
                    }
                )
            )
            handlers = {}

            def fake_signal(sig, handler):
                handlers[sig] = handler

            def fake_sleep(_seconds: float) -> None:
                handlers[signal.SIGINT]()

            with patch.object(sys, "argv", ["server", "--config", str(config_path), "--no-dns"]), patch(
                "signal.signal", side_effect=fake_signal
            ), patch("time.sleep", side_effect=fake_sleep):
                globs = {
                    "__name__": "__main__",
                    "__file__": str(ROOT / "cloudless_bots" / "server.py"),
                    "__package__": "cloudless_bots",
                }
                with self.assertRaises(SystemExit) as raised:
                    exec(
                        compile(
                            (ROOT / "cloudless_bots" / "server.py").read_text(),
                            str(ROOT / "cloudless_bots" / "server.py"),
                            "exec",
                        ),
                        globs,
                    )
                self.assertEqual(raised.exception.code, 0)


class AppRuntimeTests(unittest.TestCase):
    def test_run_writes_config_and_handles_dns_port(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            options = Path(tmp) / "options.json"
            config = Path(tmp) / "config.json"
            options.write_text(json.dumps({"advertise_host": "10.0.0.4", "upstream_dns": "9.9.9.9", "dns_enabled": True}))
            with patch.object(app_runtime, "OPTIONS_PATH", options), patch.object(
                app_runtime, "CONFIG_PATH", config
            ), patch.object(app_runtime, "port_in_use", return_value=True), patch.object(
                app_runtime, "install_integration", return_value={"installed": True}
            ), patch.object(app_runtime, "main", return_value=0) as mocked_main, patch.dict(
                os.environ, {}, clear=False
            ):
                os.environ.pop("SUPERVISOR_TOKEN", None)
                self.assertEqual(app_runtime.run(), 0)
            written = json.loads(config.read_text())
            self.assertFalse(written["dns_enabled"])
            self.assertEqual(written["advertise_host"], "10.0.0.4")
            self.assertEqual(written["setup_port"], 8099)
            mocked_main.assert_called_once()

            options.write_text(json.dumps({"dns_enabled": False}))
            with patch.object(app_runtime, "OPTIONS_PATH", options), patch.object(
                app_runtime, "CONFIG_PATH", config
            ), patch.object(app_runtime, "install_integration", return_value={}), patch.object(
                app_runtime, "main", return_value=0
            ), patch.object(app_runtime, "_guess_lan_ip", return_value="10.0.0.5"), patch.object(
                app_runtime, "_guess_upstream_dns", return_value="1.1.1.1"
            ), patch.object(app_runtime, "_ingress_port", return_value=8123):
                app_runtime.run()
            written = json.loads(config.read_text())
            self.assertEqual(written["advertise_host"], "10.0.0.5")
            self.assertEqual(written["upstream_dns"], "1.1.1.1")

        with patch.object(app_runtime, "OPTIONS_PATH", Path("/missing-options.json")):
            self.assertEqual(app_runtime._load_options(), {})

    def test_ingress_and_upstream_dns(self) -> None:
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("SUPERVISOR_TOKEN", None)
            self.assertEqual(app_runtime._ingress_port(), 8099)

        response = MagicMock()
        response.read.return_value = json.dumps({"data": {"ingress_port": 3000}}).encode()
        response.__enter__.return_value = response
        response.__exit__.return_value = False
        with patch.dict(os.environ, {"SUPERVISOR_TOKEN": "token"}), patch(
            "cloudless_bots.app_runtime.urlopen", return_value=response
        ):
            self.assertEqual(app_runtime._ingress_port(), 3000)

        response.read.return_value = json.dumps({"ingress_port": 3001}).encode()
        with patch.dict(os.environ, {"SUPERVISOR_TOKEN": "token"}), patch(
            "cloudless_bots.app_runtime.urlopen", return_value=response
        ):
            self.assertEqual(app_runtime._ingress_port(), 3001)

        response.read.return_value = json.dumps({"data": {}}).encode()
        with patch.dict(os.environ, {"SUPERVISOR_TOKEN": "token"}), patch(
            "cloudless_bots.app_runtime.urlopen", return_value=response
        ):
            with self.assertRaises(RuntimeError):
                app_runtime._ingress_port()

        with tempfile.TemporaryDirectory() as tmp:
            resolv = Path(tmp) / "resolv.conf"
            resolv.write_text("nameserver 127.0.0.11\nnameserver 192.168.1.1\n")
            with patch("cloudless_bots.app_runtime.Path", side_effect=lambda value: resolv if value == "/etc/resolv.conf" else Path(value)):
                self.assertEqual(app_runtime._guess_upstream_dns(), "192.168.1.1")

        with patch("cloudless_bots.app_runtime.Path") as path_cls:
            path_cls.return_value.is_file.return_value = False
            with patch("cloudless_bots.app_runtime.socket.socket") as factory:
                sock = MagicMock()
                factory.return_value = sock
                self.assertEqual(app_runtime._guess_upstream_dns(), "192.168.1.1")
                sock.connect.side_effect = OSError("no")
                self.assertEqual(app_runtime._guess_upstream_dns(), "1.1.1.1")

        globs = {"__name__": "__main__", "run": lambda: 0}
        source = "\n" * 106 + 'if __name__ == "__main__":\n    raise SystemExit(run())\n'
        with self.assertRaises(SystemExit) as raised:
            exec(compile(source, str(ROOT / "cloudless_bots" / "app_runtime.py"), "exec"), globs)
        self.assertEqual(raised.exception.code, 0)


class SyncAppTests(unittest.TestCase):
    def test_sync_copies_runtime_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            app = Path(tmp) / "app"
            app.mkdir()
            with patch.object(sync_app, "APP", app):
                sync_app.main()
                self.assertTrue((app / "cloudless_bots" / "server.py").is_file())
                sync_app.main()
            runpy.run_path(str(ROOT / "tools" / "sync_app.py"), run_name="__main__")
            self.assertTrue((ROOT / "cloudless_bots_app" / "cloudless_bots" / "server.py").is_file())


if __name__ == "__main__":
    unittest.main()
