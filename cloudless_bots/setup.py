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
    ) -> None:
        self.host = host
        self.port = port
        self.config = config
        self.store = store
        self.maps = maps
        self._httpd: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        config = self.config
        store = self.store
        maps = self.maps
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
                    self._json(200, build_setup_status(config, store, maps))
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
) -> dict[str, Any]:
    advertise = str(config.get("advertise_host") or "")
    mqtt_port = int(config.get("mqtt_port") or 19973)
    api_port = int(config.get("api_port") or 8787)
    upload_port = int(config.get("upload_port") or 19980)
    dns_enabled = bool(config.get("dns_enabled"))
    dns_port = int(config.get("dns_port") or 53)
    dns_note = str(config.get("dns_note") or "")

    snapshot = store.snapshot()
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
    checks = [
        _check("service", "Local service", _api_ok(api_port), "The local Cloudless Bots service is running."),
        _check("broker", "Robot connection port", _tcp_open("127.0.0.1", mqtt_port), "The robot can reach the local broker."),
        _check("uploads", "Map upload port", _tcp_open("127.0.0.1", upload_port), "The robot can upload maps to this machine."),
        _dns_check(advertise, dns_enabled, dns_port, dns_note, bool(snapshot.get("online")), rewrite),
        _check(
            "robot",
            "Robot connected",
            bool(snapshot.get("online")),
            "The robot is talking to this Home Assistant machine."
            if snapshot.get("online")
            else "Restart the robot after DNS is pointing here.",
        ),
        _check(
            "map",
            "Map uploaded",
            bool(map_info.get("available")),
            "A map is available for Home Assistant."
            if map_info.get("available")
            else "The map appears after the robot connects and uploads one.",
        ),
        _integration_check(ha),
    ]
    ready = all(item["ok"] for item in checks if item["id"] != "map") and bool(snapshot.get("online"))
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
        },
        "map_available": bool(map_info.get("available")),
        "ha": ha,
        "next_step": _next_step(checks, ha, dns_enabled, advertise, rewrite),
        "checks": checks,
        "can_restart_ha": bool(os.environ.get("SUPERVISOR_TOKEN")),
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
) -> dict[str, Any]:
    rewrite = rewrite or {}
    app_answer = query_a(DREAME_HOST, "127.0.0.1", dns_port) if dns_enabled else None
    local_answer = query_a(DREAME_HOST, "127.0.0.1", 53, timeout=0.4) if not dns_enabled else None
    system_answer = resolve_system(DREAME_HOST)
    robot_dns_ok = bool(advertise) and (
        app_answer == advertise or local_answer == advertise or system_answer == advertise
    )
    if robot_online:
        return _check("dns", "Dreame DNS", True, "The robot is connected, so DNS is already steering it here.")
    if dns_enabled and app_answer == advertise:
        detail = f"This App answers {DREAME_HOST} with {advertise}."
        if system_answer and system_answer != advertise:
            detail += " Point the robot DNS at this machine so the robot uses that answer."
        return _check("dns", "Dreame DNS", True, detail)
    if local_answer == advertise or system_answer == advertise:
        return _check("dns", "Dreame DNS", True, f"{DREAME_HOST} already resolves to {advertise}.")
    if rewrite.get("detail"):
        detail = str(rewrite["detail"])
    elif dns_note:
        detail = dns_note
    elif dns_enabled:
        detail = f"Set the robot DNS to {advertise}, then restart the robot."
    else:
        detail = f"Point Dreame DNS names at {advertise}."
    if system_answer:
        detail += f" This machine currently resolves {DREAME_HOST} to {system_answer}."
    return _check("dns", "Dreame DNS", robot_dns_ok, detail)


def _integration_check(ha: dict[str, Any]) -> dict[str, Any]:
    if ha.get("configured"):
        return _check("integration", "Home Assistant integration", True, "Cloudless Bots is set up in Home Assistant.")
    if ha.get("installed"):
        return _check(
            "integration",
            "Home Assistant integration",
            False,
            ha.get("reason") or "Finishing Cloudless Bots setup in Home Assistant.",
        )
    if ha.get("available"):
        return _check("integration", "Home Assistant integration", False, "The App is installing Cloudless Bots into Home Assistant.")
    return _check(
        "integration",
        "Home Assistant integration",
        False,
        "Open this page from the Cloudless Bots App so it can install the integration.",
    )


def _next_step(
    checks: list[dict[str, Any]],
    ha: dict[str, Any],
    dns_enabled: bool,
    advertise: str,
    rewrite: dict[str, Any] | None = None,
) -> str:
    rewrite = rewrite or {}
    by_id = {item["id"]: item for item in checks}
    if not by_id["service"]["ok"] or not by_id["broker"]["ok"]:
        return "Wait for the Cloudless Bots App to finish starting."
    if ha.get("installed") and not ha.get("configured"):
        return ha.get("reason") or "Restart Home Assistant once. Then come back to this page."
    if not by_id["dns"]["ok"]:
        if rewrite.get("can_apply"):
            return "Add the Dreame DNS rules to AdGuard Home."
        if rewrite.get("needs_login"):
            return "Add the Dreame DNS rewrites in AdGuard Home."
        if rewrite.get("instructions"):
            return "Add the Dreame DNS rules on the DNS server."
        if dns_enabled:
            return f"Set your router DNS server to {advertise}, block the robot from the internet, then restart the robot."
        return f"Point Dreame DNS names at {advertise}, block the robot from the internet, then restart the robot."
    if not by_id["robot"]["ok"]:
        return "Restart the robot and wait for it to connect."
    if not by_id["integration"]["ok"]:
        return by_id["integration"]["detail"]
    if not by_id["map"]["ok"]:
        return "The robot is connected. The map will appear after the first upload."
    return "Setup is complete. Open the vacuum entity and the Cloudless Map panel."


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
