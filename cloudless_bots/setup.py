"""Setup page and live checks for the Cloudless Bots Home Assistant App."""

from __future__ import annotations

import json
import logging
import os
import socket
import struct
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlparse
from urllib.request import urlopen

from .dns_rewrite import apply_dns_rewrite, dns_rewrite_status
from .ha_install import ensure_config_entry, integration_status, restart_home_assistant
from .maps import MapStore
from .proxy import local_control
from .state import StateStore

log = logging.getLogger("cloudless_bots.setup")

PAGE_PATH = Path(__file__).with_name("setup_page.html")
DREAME_HOST = "10000.mt.eu.iot.dreame.tech"
INGRESS_PROXY = "172.30.32.2"
LOCAL_CLIENTS = {"127.0.0.1", "::1", "localhost"}


class SetupServer:
    def __init__(
        self,
        host: str,
        port: int,
        config: dict[str, Any],
        store: StateStore,
        maps: MapStore | None = None,
        capture=None,
    ) -> None:
        self.host = host
        self.port = port
        self.config = config
        self.store = store
        self.maps = maps
        self.capture = capture
        self._httpd: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        config = self.config
        store = self.store
        maps = self.maps
        capture = self.capture
        allowed = _allowed_clients()

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, fmt: str, *args) -> None:
                log.debug(fmt, *args)

            def _client_ok(self) -> bool:
                client = self.client_address[0]
                if client in allowed:
                    return True
                self.send_error(403, "Forbidden")
                return False

            def do_GET(self) -> None:  # noqa: N802
                if not self._client_ok():
                    return
                path = urlparse(self.path).path
                if path in {"/", "/setup", "/index.html"}:
                    self._html(PAGE_PATH.read_text(encoding="utf-8"))
                    return
                if path in {"/health", "/setup/health"}:
                    self._json(200, {"ok": True, "service": "cloudless-bots-setup"})
                    return
                if path == "/setup/status":
                    self._json(200, build_setup_status(config, store, maps, capture))
                    return
                if path == "/setup/capture.zip":
                    blob = capture.zip_bytes() if capture else None
                    if not blob:
                        self.send_error(404, "Not found")
                        return
                    self.send_response(200)
                    self.send_header("Content-Type", "application/zip")
                    self.send_header("Content-Length", str(len(blob)))
                    self.send_header("Content-Disposition", "attachment; filename=cloudless-capture.zip")
                    self.send_header("Cache-Control", "no-store")
                    self.end_headers()
                    self.wfile.write(blob)
                    return
                self.send_error(404, "Not found")

            def do_POST(self) -> None:  # noqa: N802
                if not self._client_ok():
                    return
                path = urlparse(self.path).path
                if path == "/setup/restart-ha":
                    self._json(200, restart_home_assistant())
                    return
                if path == "/setup/finish":
                    self._json(200, ensure_config_entry())
                    return
                if path == "/setup/dns-rewrite":
                    self._json(200, apply_dns_rewrite(str(config.get("advertise_host") or "")))
                    return
                self.send_error(404, "Not found")

            def _html(self, body: str) -> None:
                data = body.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(data)

            def _json(self, code: int, payload: dict[str, Any]) -> None:
                data = json.dumps(payload).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(data)

        self._httpd = ThreadingHTTPServer((self.host, self.port), Handler)
        self._thread = threading.Thread(target=self._httpd.serve_forever, name="setup-server", daemon=True)
        self._thread.start()
        log.info("Setup page listening on %s:%s", self.host, self.port)

    def stop(self) -> None:
        if self._httpd:
            self._httpd.shutdown()
            self._httpd.server_close()
            self._httpd = None


def build_setup_status(
    config: dict[str, Any],
    store: StateStore,
    maps: MapStore | None = None,
    capture=None,
) -> dict[str, Any]:
    advertise = str(config.get("advertise_host") or "")
    mqtt_port = int(config.get("mqtt_port") or 19973)
    api_port = int(config.get("api_port") or 8787)
    upload_port = int(config.get("upload_port") or 19980)
    dns_enabled = bool(config.get("dns_enabled"))
    dns_port = int(config.get("dns_port") or 53)
    dns_note = str(config.get("dns_note") or "")

    snapshot = store.snapshot()
    if capture:
        capture.sync(store)
    map_info = maps.snapshot() if maps else {}
    ha = integration_status()
    if ha.get("installed") and not ha.get("configured"):
        finished = ensure_config_entry()
        if finished.get("configured"):
            ha = integration_status()
        elif finished.get("reason"):
            ha = dict(ha)
            ha["reason"] = finished["reason"]

    rewrite = dns_rewrite_status(advertise, dns_enabled)
    service_ok = _api_ok(api_port)
    broker_ok = _tcp_open("127.0.0.1", mqtt_port)
    uploads_ok = _tcp_open("127.0.0.1", upload_port)
    checks = [
        _check(
            "service",
            "Cloudless Bots is running",
            service_ok,
            "Cloudless Bots is ready." if service_ok else "Cloudless Bots is still starting.",
        ),
        _check(
            "broker",
            "Robot connection",
            broker_ok,
            "The robot can connect to Home Assistant." if broker_ok else "The robot connection is still starting.",
        ),
        _check(
            "uploads",
            "Map uploads",
            uploads_ok,
            "The robot can send its map here." if uploads_ok else "Map uploads are still starting.",
        ),
        _dns_check(
            advertise,
            dns_enabled,
            dns_port,
            dns_note,
            bool(snapshot.get("online")),
            rewrite,
            local_control(store),
        ),
        _check(
            "robot",
            "Robot connected",
            bool(snapshot.get("online")),
            "The robot is talking to Home Assistant."
            if snapshot.get("online")
            else "Turn the robot off and on after the network step is done.",
        ),
        _check(
            "map",
            "Map ready",
            bool(map_info.get("available")),
            "Home Assistant has a map of your home."
            if map_info.get("available")
            else "The map appears after the robot connects and uploads one.",
        ),
        _integration_check(ha),
    ]
    ready = all(item["ok"] for item in checks if item["id"] != "map") and bool(snapshot.get("online"))
    dns_ok = next(item["ok"] for item in checks if item["id"] == "dns")
    starting = not (service_ok and broker_ok and uploads_ok)
    ha_ready = bool(next(item["ok"] for item in checks if item["id"] == "integration"))
    return {
        "ready": ready,
        "advertise_host": advertise,
        "dns_enabled": dns_enabled,
        "dns_note": dns_note,
        "dns_rewrite": rewrite,
        "dreame_host": DREAME_HOST,
        "robot_online": bool(snapshot.get("online")),
        "robot": {
            "online": bool(snapshot.get("online")),
            "activity": snapshot.get("activity"),
            "state": snapshot.get("state"),
            "battery": snapshot.get("battery"),
            "model": snapshot.get("model"),
            "product_name": snapshot.get("product_name"),
            "supported": snapshot.get("supported"),
        },
        "map_available": bool(map_info.get("available")),
        "ha": ha,
        "next_step": _next_step(checks, ha, dns_enabled, advertise, rewrite, local_control(store)),
        "path": "local" if local_control(store) else "proxy",
        "proxy_note": (
            ""
            if local_control(store)
            else "Keep using the official Dreame app. Cloudless Bots is recording this robot and will not limit it."
        ),
        "guide": _guide(checks),
        "show_address": bool(advertise) and ha_ready and not dns_ok and not starting,
        "checks": checks,
        "can_restart_ha": bool(os.environ.get("SUPERVISOR_TOKEN")),
        "capture": capture.status() if capture else {"keeping": False, "disclaimer": "", "model": ""},
    }


def query_a(name: str, server: str, port: int = 53, timeout: float = 2.0) -> str | None:
    query = _dns_query(name)
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.settimeout(timeout)
    try:
        sock.sendto(query, (server, port))
        data, _ = sock.recvfrom(2048)
    except OSError:
        return None
    finally:
        sock.close()
    return _dns_a_answer(data)


def resolve_system(name: str) -> str | None:
    try:
        return socket.getaddrinfo(name, None, socket.AF_INET)[0][4][0]
    except OSError:
        return None


def port_in_use(port: int, udp: bool = False) -> bool:
    sock_type = socket.SOCK_DGRAM if udp else socket.SOCK_STREAM
    sock = socket.socket(socket.AF_INET, sock_type)
    try:
        sock.bind(("0.0.0.0", port))
    except OSError:
        return True
    finally:
        sock.close()
    return False


def _dns_check(
    advertise: str,
    dns_enabled: bool,
    dns_port: int,
    dns_note: str,
    robot_online: bool = False,
    rewrite: dict[str, Any] | None = None,
    local: bool = True,
) -> dict[str, Any]:
    rewrite = rewrite or {}
    app_answer = query_a(DREAME_HOST, "127.0.0.1", dns_port) if dns_enabled else None
    local_answer = query_a(DREAME_HOST, "127.0.0.1", 53, timeout=0.4) if not dns_enabled else None
    system_answer = resolve_system(DREAME_HOST)
    robot_dns_ok = bool(advertise) and (
        app_answer == advertise or local_answer == advertise or system_answer == advertise
    )
    if robot_online:
        return _check("dns", "Robot can find Home Assistant", True, "The robot is connected, so it already knows where to go.")
    if dns_enabled and app_answer == advertise:
        if system_answer == advertise:
            return _check("dns", "Robot can find Home Assistant", True, "The robot can already find Home Assistant.")
        return _check(
            "dns",
            "Robot can find Home Assistant",
            False,
            f"On your Wi-Fi router, set DNS to {advertise}.",
        )
    if local_answer == advertise or system_answer == advertise:
        return _check("dns", "Robot can find Home Assistant", True, "The robot can already find Home Assistant.")
    if rewrite.get("detail"):
        detail = str(rewrite["detail"])
    elif dns_note:
        detail = dns_note
    elif dns_enabled:
        detail = f"On your Wi-Fi router, set DNS to {advertise}, then turn the robot off and on."
    else:
        detail = f"On your DNS server, point the robot names at {advertise}."
    return _check("dns", "Robot can find Home Assistant", robot_dns_ok, detail)


def _integration_check(ha: dict[str, Any]) -> dict[str, Any]:
    if ha.get("configured"):
        return _check("integration", "Home Assistant", True, "Home Assistant is connected to Cloudless Bots.")
    if ha.get("installed"):
        return _check(
            "integration",
            "Home Assistant",
            False,
            ha.get("reason") or "Finishing the Home Assistant connection.",
        )
    if ha.get("available"):
        return _check("integration", "Home Assistant", False, "Cloudless Bots is being added to Home Assistant.")
    return _check(
        "integration",
        "Home Assistant",
        False,
        "Open this page from the Cloudless Bots App so Home Assistant can finish setup.",
    )


def _next_step(
    checks: list[dict[str, Any]],
    ha: dict[str, Any],
    dns_enabled: bool,
    advertise: str,
    rewrite: dict[str, Any] | None = None,
    local: bool = True,
) -> str:
    rewrite = rewrite or {}
    by_id = {item["id"]: item for item in checks}
    if not by_id["service"]["ok"] or not by_id["broker"]["ok"]:
        return "Wait a moment while Cloudless Bots finishes starting."
    if ha.get("installed") and not ha.get("configured"):
        return ha.get("reason") or "Restart Home Assistant once, then come back to this page."
    if not by_id["integration"]["ok"]:
        return by_id["integration"]["detail"]
    if not by_id["dns"]["ok"]:
        if rewrite.get("can_apply"):
            return "Tap Point the robot here. That lets the robot find Home Assistant."
        if rewrite.get("needs_login"):
            return "AdGuard Home needs you to sign in. Add the rules shown below."
        if rewrite.get("instructions"):
            return "Add the rules shown below on the DNS server this network already uses."
        if dns_enabled:
            if local:
                return (
                    f"On your Wi-Fi router, set DNS to {advertise}. "
                    "Then block the robot from the internet, and turn the robot off and on."
                )
            return (
                f"On your Wi-Fi router, set DNS to {advertise}. "
                "Then turn the robot off and on. Keep using the official Dreame app."
            )
        if local:
            return (
                f"On your DNS server, point the robot names at {advertise}. "
                "Then block the robot from the internet, and turn the robot off and on."
            )
        return (
            f"On your DNS server, point the robot names at {advertise}. "
            "Then turn the robot off and on. Keep using the official Dreame app."
        )
    if not by_id["robot"]["ok"]:
        return "Turn the robot off and on, then wait for it to connect."
    if not local:
        return "Keep using the official Dreame app. Download the capture when you have recorded enough."
    if not by_id["map"]["ok"]:
        return "The robot is connected. The map will appear after it uploads one."
    return "You're all set. Open the vacuum in Home Assistant, or Cloudless Map in the sidebar."


def _guide(checks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    by_id = {item["id"]: item for item in checks}
    items = [
        (
            "start",
            "Start Cloudless Bots",
            bool(by_id["service"]["ok"] and by_id["broker"]["ok"] and by_id["uploads"]["ok"]),
        ),
        ("ha", "Connect Home Assistant", bool(by_id["integration"]["ok"])),
        ("network", "Help the robot find Home Assistant", bool(by_id["dns"]["ok"])),
        ("robot", "Restart the robot", bool(by_id["robot"]["ok"])),
        ("map", "Wait for the map", bool(by_id["map"]["ok"])),
    ]
    current_set = False
    guide = []
    for step_id, title, done in items:
        current = (not done) and (not current_set)
        if current:
            current_set = True
        guide.append({"id": step_id, "title": title, "done": done, "current": current})
    return guide


def _check(check_id: str, label: str, ok: bool, detail: str) -> dict[str, Any]:
    return {"id": check_id, "label": label, "ok": bool(ok), "detail": detail}


def _api_ok(port: int) -> bool:
    try:
        with urlopen(f"http://127.0.0.1:{port}/health", timeout=2) as response:
            payload = json.loads(response.read().decode("utf-8"))
        return bool(payload.get("ok"))
    except Exception:
        return False


def _tcp_open(host: str, port: int) -> bool:
    try:
        with socket.create_connection((host, port), timeout=1.5):
            return True
    except OSError:
        return False


def _allowed_clients() -> set[str]:
    allowed = set(LOCAL_CLIENTS)
    if os.environ.get("SUPERVISOR_TOKEN"):
        allowed.add(INGRESS_PROXY)
    extra = os.environ.get("CLOUDLESS_SETUP_ALLOW")
    if extra:
        allowed.update(item.strip() for item in extra.split(",") if item.strip())
    return allowed


def _dns_query(name: str) -> bytes:
    header = struct.pack("!HHHHHH", 0x1234, 0x0100, 1, 0, 0, 0)
    question = b"".join(bytes([len(label)]) + label.encode("ascii") for label in name.split(".")) + b"\x00"
    return header + question + struct.pack("!HH", 1, 1)


def _dns_a_answer(data: bytes) -> str | None:
    if len(data) < 12:
        return None
    answers = int.from_bytes(data[6:8], "big")
    offset = 12
    try:
        offset = _skip_name(data, offset) + 4
        for _ in range(answers):
            offset = _skip_name(data, offset)
            if offset + 10 > len(data):
                return None
            rtype, _rclass, _ttl, rdlength = struct.unpack("!HHIH", data[offset : offset + 10])
            offset += 10
            rdata = data[offset : offset + rdlength]
            offset += rdlength
            if rtype == 1 and rdlength == 4:
                return socket.inet_ntoa(rdata)
    except (IndexError, OSError, struct.error):
        return None
    return None


def _skip_name(data: bytes, offset: int) -> int:
    while offset < len(data):
        length = data[offset]
        if length == 0:
            return offset + 1
        if length & 0xC0 == 0xC0:
            return offset + 2
        offset += 1 + length
    raise IndexError("truncated DNS name")
