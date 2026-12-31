"""Setup page, Home Assistant install, and DNS rewrite tests."""

from __future__ import annotations

import json
import os
import socket
import struct
import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import MagicMock, patch
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from tests.helpers import ROOT, close_http_error, free_port

from cloudless_bots.dns_rewrite import (
    _AdGuardLoginRequired,
    _adguard_probe,
    _json_request,
    _wait_for_answer,
    apply_dns_rewrite,
    dns_rewrite_status,
)
from cloudless_bots.ha_install import (
    _component_loaded,
    _copy_tree,
    _entry_configured,
    _ha_request,
    _json_request as ha_json_request,
    _needs_restart,
    ensure_config_entry,
    find_ha_config,
    install_integration,
    integration_status,
    restart_home_assistant,
)
from cloudless_bots.maps import MapStore
from cloudless_bots.setup import (
    SetupServer,
    _dns_a_answer,
    _dns_check,
    _integration_check,
    _next_step,
    _skip_name,
    build_setup_status,
    port_in_use,
    query_a,
    resolve_system,
)
from cloudless_bots.state import StateStore


class HaInstallTests(unittest.TestCase):
    def test_find_install_status_and_requests(self) -> None:
        self.assertIsNone(find_ha_config("/definitely/missing"))
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(find_ha_config(tmp), Path(tmp))
            with patch.dict(os.environ, {"CLOUDLESS_HA_CONFIG": tmp}):
                self.assertEqual(find_ha_config(), Path(tmp))
            with patch.dict(os.environ, {"CLOUDLESS_HA_CONFIG": "/missing"}):
                self.assertIsNone(find_ha_config())
            with patch.dict(os.environ, {}, clear=False):
                os.environ.pop("CLOUDLESS_HA_CONFIG", None)
                with patch("cloudless_bots.ha_install.HA_CONFIG_CANDIDATES", (Path(tmp),)):
                    self.assertEqual(find_ha_config(), Path(tmp))
                with patch("cloudless_bots.ha_install.HA_CONFIG_CANDIDATES", (Path("/missing-ha"),)):
                    self.assertIsNone(find_ha_config())

            missing = install_integration(Path(tmp), Path(tmp) / "no-src")
            self.assertFalse(missing["installed"])
            none = install_integration(None, ROOT / "custom_components" / "cloudless_bots")
            with patch("cloudless_bots.ha_install.find_ha_config", return_value=None):
                none = install_integration()
            self.assertFalse(none["available"])

            first = install_integration(Path(tmp), ROOT / "custom_components" / "cloudless_bots")
            self.assertTrue(first["updated"])
            second = install_integration(Path(tmp), ROOT / "custom_components" / "cloudless_bots")
            self.assertFalse(second["updated"])
            junk = Path(tmp) / "src"
            junk.mkdir()
            (junk / "keep.py").write_text("a")
            (junk / "__pycache__").mkdir()
            (junk / "__pycache__" / "x.pyc").write_bytes(b"x")
            (junk / ".DS_Store").write_text("x")
            nested = junk / "frontend"
            nested.mkdir()
            (nested / "app.js").write_text("js")
            dest = Path(tmp) / "dest"
            self.assertTrue(_copy_tree(junk, dest))
            self.assertFalse((dest / "__pycache__").exists())
            (dest / "keep.py").write_text("b")
            self.assertTrue(_copy_tree(junk, dest))

            with patch("cloudless_bots.ha_install.find_ha_config", return_value=None):
                status = integration_status()
            self.assertFalse(status["available"])
            with patch("cloudless_bots.ha_install._component_loaded", return_value=False), patch(
                "cloudless_bots.ha_install._entry_configured", return_value=False
            ):
                status = integration_status(Path(tmp))
            self.assertIn("Restart Home Assistant", status["reason"])
            with patch("cloudless_bots.ha_install._component_loaded", return_value=True), patch(
                "cloudless_bots.ha_install._entry_configured", return_value=True
            ):
                status = integration_status(Path(tmp))
            self.assertTrue(status["configured"])

        self.assertTrue(_needs_restart("Invalid handler specified"))
        self.assertTrue(_needs_restart("unknown handler"))
        self.assertFalse(_needs_restart("boom"))

        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("SUPERVISOR_TOKEN", None)
            self.assertIsNone(_component_loaded())
            self.assertIsNone(_entry_configured())
            self.assertFalse(ensure_config_entry()["configured"])
            self.assertFalse(restart_home_assistant()["ok"])
            with self.assertRaises(RuntimeError):
                ha_json_request("GET", "http://example")

        with patch("cloudless_bots.ha_install.integration_status", return_value={"installed": False, "reason": "no"}):
            self.assertFalse(ensure_config_entry()["attempted"])
        with patch(
            "cloudless_bots.ha_install.integration_status",
            return_value={"installed": True, "configured": True},
        ):
            self.assertTrue(ensure_config_entry()["configured"])

        with patch.dict(os.environ, {"SUPERVISOR_TOKEN": "token"}):
            with patch(
                "cloudless_bots.ha_install.integration_status",
                return_value={"installed": True, "configured": False},
            ), patch("cloudless_bots.ha_install._ha_request", side_effect=RuntimeError("Invalid handler")):
                result = ensure_config_entry()
            self.assertIn("Restart", result["reason"])
            with patch(
                "cloudless_bots.ha_install.integration_status",
                return_value={"installed": True, "configured": False},
            ), patch("cloudless_bots.ha_install._ha_request", side_effect=RuntimeError("nope")):
                result = ensure_config_entry()
            self.assertIn("Could not start", result["reason"])
            with patch(
                "cloudless_bots.ha_install.integration_status",
                return_value={"installed": True, "configured": False},
            ), patch("cloudless_bots.ha_install._ha_request", return_value=["bad"]):
                result = ensure_config_entry()
            self.assertIn("unexpected", result["reason"])
            with patch(
                "cloudless_bots.ha_install.integration_status",
                return_value={"installed": True, "configured": False},
            ), patch(
                "cloudless_bots.ha_install._ha_request",
                return_value={"type": "abort", "reason": "already_configured"},
            ):
                self.assertTrue(ensure_config_entry()["configured"])
            with patch(
                "cloudless_bots.ha_install.integration_status",
                return_value={"installed": True, "configured": False},
            ), patch("cloudless_bots.ha_install._ha_request", return_value={"type": "form"}):
                result = ensure_config_entry()
            self.assertIn("did not start", result["reason"])

            def finish_fail(method, path, body=None):
                if path.endswith("/flow"):
                    return {"type": "form", "flow_id": "abc"}
                raise RuntimeError("finish")

            with patch(
                "cloudless_bots.ha_install.integration_status",
                return_value={"installed": True, "configured": False},
            ), patch("cloudless_bots.ha_install._ha_request", side_effect=finish_fail):
                result = ensure_config_entry()
            self.assertIn("Could not finish", result["reason"])

            def finish_other(method, path, body=None):
                if path.endswith("/flow"):
                    return {"type": "form", "flow_id": "abc"}
                return {"type": "form"}

            with patch(
                "cloudless_bots.ha_install.integration_status",
                return_value={"installed": True, "configured": False},
            ), patch("cloudless_bots.ha_install._ha_request", side_effect=finish_other):
                result = ensure_config_entry()
            self.assertIn("did not create", result["reason"])

            def finish_abort(method, path, body=None):
                if path.endswith("/flow"):
                    return {"type": "form", "flow_id": "abc"}
                return {"type": "abort"}

            with patch(
                "cloudless_bots.ha_install.integration_status",
                return_value={"installed": True, "configured": False},
            ), patch("cloudless_bots.ha_install._ha_request", side_effect=finish_abort):
                self.assertTrue(ensure_config_entry()["configured"])

            with patch("cloudless_bots.ha_install._supervisor_request", side_effect=RuntimeError("down")):
                self.assertFalse(restart_home_assistant()["ok"])
            with patch("cloudless_bots.ha_install._supervisor_request", return_value={}):
                self.assertTrue(restart_home_assistant()["ok"])

            with patch("cloudless_bots.ha_install._ha_request", return_value={"components": ["cloudless_bots"]}):
                self.assertTrue(_component_loaded())
            with patch("cloudless_bots.ha_install._ha_request", return_value=["nope"]):
                self.assertIsNone(_component_loaded())
            with patch("cloudless_bots.ha_install._ha_request", side_effect=RuntimeError("x")):
                self.assertIsNone(_component_loaded())
            with patch(
                "cloudless_bots.ha_install._ha_request",
                return_value={"entries": [{"domain": "cloudless_bots"}]},
            ):
                self.assertTrue(_entry_configured())
            with patch(
                "cloudless_bots.ha_install._ha_request",
                return_value={"config_entries": [{"domain": "other"}]},
            ):
                self.assertFalse(_entry_configured())
            with patch("cloudless_bots.ha_install._ha_request", return_value=[{"domain": "cloudless_bots"}]):
                self.assertTrue(_entry_configured())
            with patch("cloudless_bots.ha_install._ha_request", return_value={"entries": "nope"}):
                self.assertIsNone(_entry_configured())
            with patch("cloudless_bots.ha_install._ha_request", return_value=None):
                self.assertIsNone(_entry_configured())

            self.assertEqual(_ha_request.__name__, "_ha_request")

        response = MagicMock()
        response.read.return_value = b""
        response.__enter__.return_value = response
        response.__exit__.return_value = False
        with patch.dict(os.environ, {"SUPERVISOR_TOKEN": "token"}), patch(
            "cloudless_bots.ha_install.urlopen", return_value=response
        ):
            self.assertEqual(ha_json_request("GET", "http://supervisor/x"), {})
        response.read.return_value = b'{"ok": true}'
        with patch.dict(os.environ, {"SUPERVISOR_TOKEN": "token"}), patch(
            "cloudless_bots.ha_install.urlopen", return_value=response
        ):
            self.assertTrue(ha_json_request("POST", "http://supervisor/x", {"a": 1})["ok"])

        http_error = HTTPError("http://x", 500, "err", hdrs=None, fp=BytesIO(b"fail"))
        with patch.dict(os.environ, {"SUPERVISOR_TOKEN": "token"}), patch(
            "cloudless_bots.ha_install.urlopen", side_effect=http_error
        ):
            with self.assertRaises(RuntimeError):
                ha_json_request("GET", "http://x")
        self.assertTrue(http_error.closed)
        http_error.close()
        with patch.dict(os.environ, {"SUPERVISOR_TOKEN": "token"}), patch(
            "cloudless_bots.ha_install.urlopen", side_effect=URLError("down")
        ):
            with self.assertRaises(RuntimeError):
                ha_json_request("GET", "http://x")
        with patch.dict(os.environ, {"SUPERVISOR_TOKEN": "token"}), patch(
            "cloudless_bots.ha_install.urlopen", side_effect=URLError(None)
        ):
            with self.assertRaises(RuntimeError):
                ha_json_request("GET", "http://x")


class DnsRewriteTests(unittest.TestCase):
    def test_status_and_apply_branches(self) -> None:
        self.assertFalse(dns_rewrite_status("192.168.1.50", True)["needed"])
        self.assertFalse(dns_rewrite_status("", False)["needed"])
        self.assertFalse(apply_dns_rewrite("")["ok"])

        with patch("cloudless_bots.dns_rewrite._query_a", return_value="192.168.1.50"), patch(
            "cloudless_bots.dns_rewrite._adguard_probe", return_value="ok"
        ):
            status = dns_rewrite_status("192.168.1.50", False)
            self.assertTrue(status["applied"])
            self.assertTrue(apply_dns_rewrite("192.168.1.50")["ok"])
        with patch("cloudless_bots.dns_rewrite._query_a", return_value="192.168.1.50"), patch(
            "cloudless_bots.dns_rewrite._adguard_probe", return_value="missing"
        ):
            self.assertEqual(dns_rewrite_status("192.168.1.50", False)["provider"], "")

        with patch("cloudless_bots.dns_rewrite._query_a", return_value=None), patch(
            "cloudless_bots.dns_rewrite._adguard_probe", return_value="ok"
        ), patch("cloudless_bots.dns_rewrite._apply_adguard", side_effect=_AdGuardLoginRequired("login")):
            result = apply_dns_rewrite("192.168.1.50")
        self.assertTrue(result["needs_login"])

        with patch("cloudless_bots.dns_rewrite._query_a", return_value=None), patch(
            "cloudless_bots.dns_rewrite._adguard_probe", return_value="ok"
        ), patch("cloudless_bots.dns_rewrite._apply_adguard", side_effect=RuntimeError("save failed")):
            result = apply_dns_rewrite("192.168.1.50")
        self.assertIn("save failed", result["reason"])

        with patch("cloudless_bots.dns_rewrite._query_a", return_value=None), patch(
            "cloudless_bots.dns_rewrite._adguard_probe", return_value="ok"
        ), patch("cloudless_bots.dns_rewrite._apply_adguard"), patch(
            "cloudless_bots.dns_rewrite._wait_for_answer", return_value=False
        ):
            result = apply_dns_rewrite("192.168.1.50")
        self.assertFalse(result["ok"])

        existing = [
            "skip",
            {"domain": "*.dreame.tech.", "answer": "10.0.0.1", "enabled": True},
            {"domain": "dreame.tech", "answer": "192.168.1.50", "enabled": False},
        ]
        calls = []

        def fake_request(method, path, body=None):
            calls.append((method, path, body))
            if path == "/control/rewrite/settings":
                return {"enabled": False}
            if path == "/control/rewrite/list":
                return existing
            return {}

        with patch("cloudless_bots.dns_rewrite._adguard_request", side_effect=fake_request):
            from cloudless_bots.dns_rewrite import _apply_adguard

            _apply_adguard("192.168.1.50")
        self.assertTrue(any(path == "/control/rewrite/settings/update" for _, path, _ in calls))
        self.assertTrue(any(path == "/control/rewrite/update" for _, path, _ in calls))
        self.assertTrue(any(path == "/control/rewrite/add" for _, path, _ in calls))

        with patch("cloudless_bots.dns_rewrite._adguard_request", return_value={"raw": "nope"}):
            from cloudless_bots.dns_rewrite import _apply_adguard

            with self.assertRaises(_AdGuardLoginRequired):
                _apply_adguard("192.168.1.50")

        with patch("cloudless_bots.dns_rewrite._adguard_request", side_effect=_AdGuardLoginRequired("x")):
            self.assertEqual(_adguard_probe(), "login")
        with patch("cloudless_bots.dns_rewrite._adguard_request", side_effect=RuntimeError("x")):
            self.assertEqual(_adguard_probe(), "missing")
        with patch("cloudless_bots.dns_rewrite._adguard_request", return_value=[]):
            self.assertEqual(_adguard_probe(), "ok")
        with patch("cloudless_bots.dns_rewrite._adguard_request", return_value={"raw": "Please login"}):
            self.assertEqual(_adguard_probe(), "login")
        with patch("cloudless_bots.dns_rewrite._adguard_request", return_value={"raw": "<html>hi"}):
            self.assertEqual(_adguard_probe(), "login")
        with patch("cloudless_bots.dns_rewrite._adguard_request", return_value={"raw": "other"}):
            self.assertEqual(_adguard_probe(), "missing")
        with patch("cloudless_bots.dns_rewrite._adguard_request", return_value="x"):
            self.assertEqual(_adguard_probe(), "missing")

        with patch("cloudless_bots.dns_rewrite._query_a", side_effect=[None, "192.168.1.50"]), patch(
            "cloudless_bots.dns_rewrite.time.sleep"
        ):
            self.assertTrue(_wait_for_answer("192.168.1.50", timeout=2))
        with patch("cloudless_bots.dns_rewrite._query_a", return_value=None), patch(
            "cloudless_bots.dns_rewrite.time.time", side_effect=[0, 0, 20]
        ), patch("cloudless_bots.dns_rewrite.time.sleep"):
            self.assertFalse(_wait_for_answer("192.168.1.50", timeout=12))

        response = MagicMock()
        response.read.return_value = b""
        response.__enter__.return_value = response
        response.__exit__.return_value = False
        with patch("cloudless_bots.dns_rewrite.urlopen", return_value=response):
            self.assertEqual(_json_request("GET", "http://127.0.0.1:45158/x", headers={"X": "1"}), {})
        response.read.return_value = b"not-json"
        with patch("cloudless_bots.dns_rewrite.urlopen", return_value=response):
            self.assertEqual(_json_request("GET", "http://127.0.0.1:9/x")["raw"], "not-json")
        response.read.return_value = b'{"ok":1}'
        with patch("cloudless_bots.dns_rewrite.urlopen", return_value=response):
            self.assertEqual(_json_request("POST", "http://127.0.0.1:9/x", {"a": 1})["ok"], 1)

        login = HTTPError("http://127.0.0.1:45158/x", 401, "no", hdrs=None, fp=BytesIO(b"login"))
        with patch("cloudless_bots.dns_rewrite.urlopen", side_effect=login):
            with self.assertRaises(_AdGuardLoginRequired):
                _json_request("GET", "http://127.0.0.1:45158/x")
        self.assertTrue(login.closed)
        login.close()
        other = HTTPError("http://127.0.0.1:9/x", 500, "no", hdrs=None, fp=BytesIO(b"fail"))
        with patch("cloudless_bots.dns_rewrite.urlopen", side_effect=other):
            with self.assertRaises(RuntimeError):
                _json_request("GET", "http://127.0.0.1:9/x")
        self.assertTrue(other.closed)
        other.close()
        with patch("cloudless_bots.dns_rewrite.urlopen", side_effect=URLError("down")):
            with self.assertRaises(RuntimeError):
                _json_request("GET", "http://127.0.0.1:9/x")
        with patch("cloudless_bots.dns_rewrite.urlopen", side_effect=URLError(None)):
            with self.assertRaises(RuntimeError):
                _json_request("GET", "http://127.0.0.1:9/x")


class SetupTests(unittest.TestCase):
    def test_status_helpers_and_http(self) -> None:
        self.assertIsNone(query_a("example.com", "127.0.0.1", 1, timeout=0.1))
        self.assertIsNone(resolve_system("definitely-missing.invalid"))
        port = free_port()
        self.assertFalse(port_in_use(port))
        sock = socket.socket()
        sock.bind(("0.0.0.0", port))
        try:
            self.assertTrue(port_in_use(port))
        finally:
            sock.close()
        udp_port = free_port()
        self.assertFalse(port_in_use(udp_port, udp=True))

        self.assertIsNone(_dns_a_answer(b"short"))
        self.assertIsNone(_dns_a_answer(_answer_packet(rtype=28)))
        self.assertEqual(_dns_a_answer(_answer_packet()), "192.168.1.50")
        compressed = _compressed_answer()
        self.assertEqual(_dns_a_answer(compressed), "10.0.0.8")
        truncated = _answer_packet()[:20]
        self.assertIsNone(_dns_a_answer(truncated))
        with self.assertRaises(IndexError):
            _skip_name(b"\x03ab", 0)
        self.assertEqual(_skip_name(b"\xc0\x0c", 0), 2)

        store = StateStore()
        checks = [
            {"id": "service", "ok": False},
            {"id": "broker", "ok": True},
            {"id": "dns", "ok": False},
            {"id": "robot", "ok": False},
            {"id": "integration", "ok": False, "detail": "need ha"},
            {"id": "map", "ok": False},
        ]
        self.assertIn("finish starting", _next_step(checks, {}, True, "1.1.1.1"))
        checks[0]["ok"] = True
        self.assertIn("Restart Home Assistant", _next_step(checks, {"installed": True, "configured": False}, True, "1.1.1.1"))
        self.assertIn(
            "AdGuard Home",
            _next_step(checks, {"installed": True, "configured": True}, False, "1.1.1.1", {"can_apply": True}),
        )
        self.assertIn(
            "rewrites",
            _next_step(checks, {"installed": True, "configured": True}, False, "1.1.1.1", {"needs_login": True}),
        )
        self.assertIn(
            "DNS server",
            _next_step(checks, {"installed": True, "configured": True}, False, "1.1.1.1", {"instructions": "add"}),
        )
        self.assertIn("router DNS", _next_step(checks, {"installed": True, "configured": True}, True, "1.1.1.1"))
        self.assertIn("Point Dreame DNS", _next_step(checks, {"installed": True, "configured": True}, False, "1.1.1.1"))
        checks[2]["ok"] = True
        self.assertIn("Restart the robot", _next_step(checks, {"configured": True}, True, "1.1.1.1"))
        checks[3]["ok"] = True
        self.assertEqual(_next_step(checks, {"configured": True}, True, "1.1.1.1"), "need ha")
        checks[4]["ok"] = True
        self.assertIn("map will appear", _next_step(checks, {"configured": True}, True, "1.1.1.1"))
        checks[5]["ok"] = True
        self.assertIn("Setup is complete", _next_step(checks, {"configured": True}, True, "1.1.1.1"))

        self.assertTrue(_integration_check({"configured": True})["ok"])
        self.assertIn("Restart", _integration_check({"installed": True, "reason": "Restart now"})["detail"])
        self.assertIn("Finishing", _integration_check({"installed": True})["detail"])
        self.assertIn("installing", _integration_check({"available": True})["detail"])
        self.assertIn("Open this page", _integration_check({})["detail"])

        online = _dns_check("1.1.1.1", False, 53, "", robot_online=True)
        self.assertTrue(online["ok"])
        with patch("cloudless_bots.setup.query_a", return_value="1.1.1.1"), patch(
            "cloudless_bots.setup.resolve_system", return_value="8.8.8.8"
        ):
            detail = _dns_check("1.1.1.1", True, 53, "")
        self.assertIn("Point the robot DNS", detail["detail"])
        with patch("cloudless_bots.setup.query_a", return_value="1.1.1.1"), patch(
            "cloudless_bots.setup.resolve_system", return_value=None
        ):
            self.assertTrue(_dns_check("1.1.1.1", False, 53, "")["ok"])
        with patch("cloudless_bots.setup.query_a", return_value=None), patch(
            "cloudless_bots.setup.resolve_system", return_value="9.9.9.9"
        ):
            detail = _dns_check("1.1.1.1", False, 53, "", rewrite={"detail": "rewrite please"})
            self.assertIn("rewrite please", detail["detail"])
            detail = _dns_check("1.1.1.1", False, 53, "note here")
            self.assertIn("note here", detail["detail"])
            detail = _dns_check("1.1.1.1", True, 53, "")
            self.assertIn("Set the robot DNS", detail["detail"])
            detail = _dns_check("1.1.1.1", False, 53, "")
            self.assertIn("currently resolves", detail["detail"])

        config = {
            "advertise_host": "127.0.0.1",
            "mqtt_port": free_port(),
            "api_port": free_port(),
            "upload_port": free_port(),
            "dns_enabled": False,
        }
        with patch(
            "cloudless_bots.setup.integration_status",
            return_value={"available": True, "installed": True, "configured": False, "reason": "wait"},
        ), patch(
            "cloudless_bots.setup.ensure_config_entry",
            return_value={"configured": True},
        ), patch(
            "cloudless_bots.setup.integration_status",
            side_effect=[
                {"available": True, "installed": True, "configured": False, "reason": "wait"},
                {"available": True, "installed": True, "configured": True, "reason": ""},
            ],
        ):
            status = build_setup_status(config, store, None)
        self.assertTrue(status["ha"]["configured"])

        with patch(
            "cloudless_bots.setup.integration_status",
            return_value={"available": True, "installed": True, "configured": False, "reason": "wait"},
        ), patch(
            "cloudless_bots.setup.ensure_config_entry",
            return_value={"configured": False, "reason": "still waiting"},
        ):
            status = build_setup_status(config, store, MapStore(Path(tempfile.mkdtemp())))
        self.assertEqual(status["ha"]["reason"], "still waiting")

        setup_port = free_port()
        with patch("cloudless_bots.setup._allowed_clients", return_value=set()):
            server = SetupServer("127.0.0.1", setup_port, config, store, None)
            server.start()
            try:
                with self.assertRaises(HTTPError) as raised:
                    urlopen(f"http://127.0.0.1:{setup_port}/", timeout=3)
                self.assertEqual(close_http_error(raised), 403)
                req = Request(f"http://127.0.0.1:{setup_port}/setup/finish", data=b"{}", method="POST")
                with self.assertRaises(HTTPError) as raised:
                    urlopen(req, timeout=3)
                self.assertEqual(close_http_error(raised), 403)
            finally:
                server.stop()

        setup_port = free_port()
        with patch.dict(os.environ, {"SUPERVISOR_TOKEN": "token", "CLOUDLESS_SETUP_ALLOW": "10.0.0.9, "}):
            server = SetupServer("127.0.0.1", setup_port, config, store, None)
            server.start()
            try:
                with urlopen(f"http://127.0.0.1:{setup_port}/setup", timeout=3) as response:
                    self.assertIn("Cloudless Bots setup", response.read().decode())
                with urlopen(f"http://127.0.0.1:{setup_port}/index.html", timeout=3) as response:
                    self.assertEqual(response.status, 200)
                with urlopen(f"http://127.0.0.1:{setup_port}/health", timeout=3) as response:
                    self.assertTrue(json.loads(response.read())["ok"])
                with urlopen(f"http://127.0.0.1:{setup_port}/setup/health", timeout=3) as response:
                    self.assertTrue(json.loads(response.read())["ok"])
                with self.assertRaises(HTTPError) as raised:
                    urlopen(f"http://127.0.0.1:{setup_port}/missing", timeout=3)
                self.assertEqual(close_http_error(raised), 404)
                with patch("cloudless_bots.setup.restart_home_assistant", return_value={"ok": True}):
                    req = Request(f"http://127.0.0.1:{setup_port}/setup/restart-ha", data=b"{}", method="POST")
                    with urlopen(req, timeout=3) as response:
                        self.assertTrue(json.loads(response.read())["ok"])
                with patch("cloudless_bots.setup.ensure_config_entry", return_value={"configured": True}):
                    req = Request(f"http://127.0.0.1:{setup_port}/setup/finish", data=b"{}", method="POST")
                    with urlopen(req, timeout=3) as response:
                        self.assertTrue(json.loads(response.read())["configured"])
                with patch("cloudless_bots.setup.apply_dns_rewrite", return_value={"ok": True}):
                    req = Request(f"http://127.0.0.1:{setup_port}/setup/dns-rewrite", data=b"{}", method="POST")
                    with urlopen(req, timeout=3) as response:
                        self.assertTrue(json.loads(response.read())["ok"])
                req = Request(f"http://127.0.0.1:{setup_port}/setup/nope", data=b"{}", method="POST")
                with self.assertRaises(HTTPError) as raised:
                    urlopen(req, timeout=3)
                self.assertEqual(close_http_error(raised), 404)
            finally:
                server.stop()
            server.stop()


def _answer_packet(rtype: int = 1) -> bytes:
    query_name = b"\x07example\x03com\x00"
    header = struct.pack("!HHHHHH", 0x1234, 0x8180, 1, 1, 0, 0)
    question = query_name + struct.pack("!HH", 1, 1)
    answer = query_name + struct.pack("!HHIH", rtype, 1, 30, 4) + socket.inet_aton("192.168.1.50")
    return header + question + answer


def _compressed_answer() -> bytes:
    header = struct.pack("!HHHHHH", 0x1234, 0x8180, 1, 1, 0, 0)
    question = b"\x07example\x03com\x00" + struct.pack("!HH", 1, 1)
    answer = b"\xc0\x0c" + struct.pack("!HHIH", 1, 1, 30, 4) + socket.inet_aton("10.0.0.8")
    return header + question + answer


if __name__ == "__main__":
    unittest.main()
