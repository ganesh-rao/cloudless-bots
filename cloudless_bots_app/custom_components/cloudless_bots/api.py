"""Tiny HTTP client for the local Cloudless Bots service."""

from __future__ import annotations

import json
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


def _api_error(exc: Exception) -> ConnectionError:
    if isinstance(exc, HTTPError):
        try:
            payload = json.loads(exc.read().decode())
            detail = payload.get("error") or str(exc)
        except Exception:
            detail = str(exc)
        return ConnectionError(f"cloudless-bots API error: {detail}")
    return ConnectionError(f"cloudless-bots API unavailable: {exc}")


class CloudlessBotsApi:
    def __init__(self, host: str, port: int) -> None:
        self.base = f"http://{host}:{port}"

    def status(self) -> dict[str, Any]:
        return self._request("GET", "/status")

    def catalog(self) -> dict[str, Any]:
        return self._request("GET", "/catalog")

    def map_info(self) -> dict[str, Any]:
        return self._request("GET", "/map")

    def map_png(self) -> bytes | None:
        req = Request(self.base + "/map.png", method="GET")
        try:
            with urlopen(req, timeout=10) as response:
                return response.read()
        except HTTPError as exc:
            try:
                if exc.code == 404:
                    return None
                raise _api_error(exc) from exc
            finally:
                exc.close()
        except URLError as exc:
            raise _api_error(exc) from exc

    def start(self) -> dict[str, Any]:
        return self._request("POST", "/start")

    def pause(self) -> dict[str, Any]:
        return self._request("POST", "/pause")

    def stop(self) -> dict[str, Any]:
        return self._request("POST", "/stop")

    def dock(self) -> dict[str, Any]:
        return self._request("POST", "/dock")

    def locate(self) -> dict[str, Any]:
        return self._request("POST", "/locate")

    def refresh(self) -> dict[str, Any]:
        return self._request("POST", "/refresh")

    def set_fan_speed(self, speed: str) -> dict[str, Any]:
        return self._request("POST", "/fan_speed", {"speed": speed})

    def set_property(self, siid: int, piid: int, value: Any) -> dict[str, Any]:
        return self._request("POST", "/property", {"siid": siid, "piid": piid, "value": value})

    def set_auto_switch(self, key: str, value: Any) -> dict[str, Any]:
        return self._request("POST", "/auto_switch", {"key": key, "value": value})

    def set_ai(self, bit: int, enabled: bool) -> dict[str, Any]:
        return self._request("POST", "/ai", {"bit": bit, "enabled": enabled})

    def command(self, path: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        return self._request("POST", path, payload or {})

    def clean_rooms(self, rooms: list[int], repeats: int = 1) -> dict[str, Any]:
        return self._request("POST", "/rooms", {"rooms": rooms, "repeats": repeats})

    def _request(self, method: str, path: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        data = None if payload is None else json.dumps(payload).encode()
        headers = {"Content-Type": "application/json"} if data is not None else {}
        req = Request(self.base + path, data=data, method=method, headers=headers)
        try:
            with urlopen(req, timeout=30) as response:
                return json.loads(response.read().decode())
        except HTTPError as exc:
            try:
                raise _api_error(exc) from exc
            finally:
                exc.close()
        except URLError as exc:
            raise _api_error(exc) from exc
