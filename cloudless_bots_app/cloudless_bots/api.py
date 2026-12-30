"""Local HTTP API consumed by the Home Assistant integration."""

from __future__ import annotations

import json
import logging
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import urlparse

from .history import HistoryStore
from .mapping import ACTIONS, catalog
from .maps import MapStore
from .protocol import DreameProtocol
from .schedule import parse_schedule
from .state import StateStore

log = logging.getLogger("cloudless_bots.api")


class ApiServer:
    def __init__(
        self,
        host: str,
        port: int,
        store: StateStore,
        protocol: DreameProtocol,
        maps: MapStore | None = None,
        history: HistoryStore | None = None,
    ) -> None:
        self.host = host
        self.port = port
        self.store = store
        self.protocol = protocol
        self.maps = maps
        self.history = history
        self._httpd: ThreadingHTTPServer | None = None

    def start(self) -> None:
        store = self.store
        protocol = self.protocol
        maps = self.maps
        history = self.history

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, fmt: str, *args) -> None:
                log.debug(fmt, *args)

            def do_GET(self) -> None:  # noqa: N802
                path = urlparse(self.path).path
                if path in {"/", "/health"}:
                    self._json(200, {"ok": True, "service": "cloudless-bots"})
                    return
                if path == "/status":
                    payload = store.snapshot()
                    if maps:
                        payload["map"] = maps.snapshot()
                        payload["rooms"] = payload["map"].get("rooms") or []
                    payload["schedules"] = parse_schedule((payload.get("properties") or {}).get("8.2"))
                    if history:
                        history.observe(payload, payload.get("map") if isinstance(payload.get("map"), dict) else None)
                        payload["history"] = history.snapshot(payload)
                    self._json(200, payload)
                    return
                if path == "/schedules":
                    snapshot = store.snapshot()
                    self._json(200, {"schedules": parse_schedule((snapshot.get("properties") or {}).get("8.2"))})
                    return
                if path == "/history":
                    snapshot = store.snapshot()
                    if maps:
                        snapshot["map"] = maps.snapshot()
                    if history:
                        history.observe(snapshot, snapshot.get("map") if isinstance(snapshot.get("map"), dict) else None)
                        self._json(200, history.snapshot(snapshot))
                    else:
                        self._json(200, {"sessions": []})
                    return
                if path == "/catalog":
                    self._json(200, catalog())
                    return
                if path == "/map":
                    self._json(200, maps.snapshot() if maps else {"available": False, "rooms": []})
                    return
                if path == "/map.png":
                    png = maps.png() if maps else None
                    if not png:
                        self._json(404, {"error": "map not available"})
                        return
                    self.send_response(200)
                    self.send_header("Content-Type", "image/png")
                    self.send_header("Content-Length", str(len(png)))
                    self.end_headers()
                    self.wfile.write(png)
                    return
                self._json(404, {"error": "not found"})

            def do_POST(self) -> None:  # noqa: N802
                path = urlparse(self.path).path
                body = self._read_json()
                try:
                    result = _dispatch(protocol, path, body, maps)
                    if result is None:
                        self._json(404, {"error": "not found"})
                        return
                    if maps:
                        store.set_map_info(maps.snapshot())
                    self._json(200, {"ok": True, "result": result, "status": store.snapshot()})
                except Exception as exc:
                    store.set_error(str(exc))
                    self._json(503, {"ok": False, "error": str(exc), "status": store.snapshot()})

            def _read_json(self) -> dict[str, Any]:
                length = int(self.headers.get("Content-Length") or 0)
                if length <= 0:
                    return {}
                raw = self.rfile.read(length)
                if not raw:
                    return {}
                try:
                    data = json.loads(raw.decode())
                except Exception:
                    return {}
                return data if isinstance(data, dict) else {}

            def _json(self, code: int, payload: dict) -> None:
                body = json.dumps(payload).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        self._httpd = ThreadingHTTPServer((self.host, self.port), Handler)
        import threading

        thread = threading.Thread(target=self._httpd.serve_forever, name="api-server", daemon=True)
        thread.start()
        log.info("API listening on %s:%s", self.host, self.port)

    def stop(self) -> None:
        if self._httpd:
            self._httpd.shutdown()
            self._httpd.server_close()
            self._httpd = None


def _dispatch(
    protocol: DreameProtocol,
    path: str,
    body: dict[str, Any],
    maps: MapStore | None = None,
) -> dict[str, Any] | None:
    simple = {
        "/start": protocol.start,
        "/pause": protocol.pause,
        "/stop": protocol.stop,
        "/dock": protocol.dock,
        "/locate": protocol.locate,
        "/refresh": lambda: protocol.refresh(full=True),
        "/clear_warning": protocol.clear_warning,
        "/wash": protocol.wash,
        "/dry": protocol.dry,
        "/stop_dry": protocol.stop_dry,
        "/auto_empty": protocol.auto_empty,
        "/request_map": protocol.request_map,
    }
    if path in simple:
        return simple[path]()
    if path == "/fan_speed":
        return protocol.set_fan_speed(str(body.get("speed") or body.get("value") or ""))
    if path == "/property":
        return protocol.set_property(int(body["siid"]), int(body["piid"]), body.get("value"))
    if path == "/properties":
        return protocol.set_properties(list(body.get("properties") or []))
    if path == "/auto_switch":
        return protocol.set_auto_switch(str(body["key"]), body.get("value"))
    if path == "/ai":
        return protocol.set_ai_bit(int(body["bit"]), bool(body.get("enabled")))
    if path == "/rooms":
        rooms = [int(item) for item in (body.get("rooms") or [])]
        return protocol.clean_rooms(rooms, int(body.get("repeats") or 1))
    if path == "/zone":
        return protocol.clean_zone(list(body.get("zones") or []), int(body.get("repeats") or 1))
    if path == "/spot":
        return protocol.clean_spot(int(body["x"]), int(body["y"]))
    if path == "/map/zones":
        return protocol.set_restricted_zones(
            walls=body.get("walls") if "walls" in body else None,
            zones=body.get("zones") if "zones" in body else None,
            no_mops=body.get("no_mops") if "no_mops" in body else None,
        )
    if path == "/map/merge":
        rooms = [int(item) for item in (body.get("rooms") or [])]
        return protocol.merge_rooms(rooms, body.get("map_id"))
    if path == "/map/split":
        return protocol.split_room(int(body["room"]), list(body.get("line") or []), body.get("map_id"))
    if path == "/map/rename":
        return protocol.rename_room(
            int(body["room"]),
            body.get("name"),
            body.get("type"),
            body.get("map_id"),
        )
    if path == "/schedule":
        return protocol.save_schedule(body)
    if path == "/schedule/delete":
        return protocol.delete_schedule(int(body["id"]))
    if path == "/action":
        name = str(body.get("name") or "")
        if name in ACTIONS:
            return protocol.reset_consumable(name) if name.startswith("reset_") else protocol.action(*ACTIONS[name])
        if "siid" in body and "aiid" in body:
            return protocol.action(int(body["siid"]), int(body["aiid"]), body.get("in") or [])
        raise ValueError("unknown action")
    if path.startswith("/reset_"):
        name = path[1:]
        if name in ACTIONS:
            return protocol.reset_consumable(name)
    return None
