"""In-memory robot state derived from Dreame MQTT traffic."""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from typing import Any

from .mapping import HA_ACTIVITY, STATE_NAMES, named_status, public_properties
from .models import describe_model, model_from_firmware, normalize_model


@dataclass
class RobotState:
    online: bool = False
    did: str | None = None
    model: str | None = None
    firmware: str | None = None
    client_id: str | None = None
    last_seen: float | None = None
    properties: dict[str, Any] = field(default_factory=dict)
    last_error: str | None = None
    map_info: dict[str, Any] = field(default_factory=dict)

    def snapshot(self) -> dict[str, Any]:
        state_code = self.properties.get("2.1")
        battery = self.properties.get("3.1")
        charging = self.properties.get("3.2")
        status = self.properties.get("4.1")
        activity = HA_ACTIVITY.get(state_code, "idle" if self.online else "unavailable")
        if not self.online:
            activity = "unavailable"
        public = public_properties(self.properties)
        firmware = self.firmware
        if not firmware:
            version = self.properties.get("99.17")
            if isinstance(version, str) and version:
                firmware = version.split(",")[1] if "," in version else version
        named = named_status(
            public,
            {
                "firmware": firmware,
                "map": self.map_info,
                "rooms": self.map_info.get("rooms") or [],
            },
        )
        model_id = self.model or model_from_firmware(self.properties.get("99.17"))
        identity = describe_model(model_id)
        return {
            "online": self.online,
            "model": identity["model"],
            "product_name": identity["product_name"],
            "supported": identity["supported"],
            "firmware": firmware,
            "last_seen": self.last_seen,
            "state_code": state_code,
            "state": STATE_NAMES.get(state_code, "unknown"),
            "activity": activity,
            "battery": battery,
            "charging_status": charging,
            "status_code": status,
            "error_code": self.properties.get("2.2"),
            "properties": public,
            "last_error": self.last_error,
            **named,
        }


class StateStore:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.state = RobotState()

    def mark_online(self, client_id: str, did: str | None = None) -> None:
        with self._lock:
            self.state.online = True
            self.state.client_id = client_id
            if did:
                self.state.did = did
            self.state.last_seen = time.time()
            self.state.last_error = None

    def mark_offline(self) -> None:
        with self._lock:
            self.state.online = False

    def touch(self) -> None:
        with self._lock:
            self.state.last_seen = time.time()
            self.state.online = True

    def set_identity(self, *, did: str | None = None, model: str | None = None, firmware: str | None = None) -> None:
        with self._lock:
            if did:
                self.state.did = did
            if model:
                self.state.model = normalize_model(model) or model
            if firmware:
                self.state.firmware = firmware
            self.state.last_seen = time.time()

    def update_properties(self, items: list[dict[str, Any]]) -> None:
        with self._lock:
            for item in items:
                if not isinstance(item, dict):
                    continue
                siid = item.get("siid")
                piid = item.get("piid")
                if siid is None or piid is None:
                    continue
                if item.get("code") not in (None, 0):
                    continue
                if "value" not in item:
                    continue
                self.state.properties[f"{siid}.{piid}"] = item.get("value")
            self.state.last_seen = time.time()
            self.state.online = True

    def set_map_info(self, info: dict[str, Any]) -> None:
        with self._lock:
            self.state.map_info = info
            self.state.last_seen = time.time()

    def set_error(self, message: str) -> None:
        with self._lock:
            self.state.last_error = message

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return self.state.snapshot()

    def full_snapshot(self) -> dict[str, Any]:
        with self._lock:
            data = self.state.snapshot()
            data["did"] = self.state.did
            data["client_id"] = self.state.client_id
            data["properties"] = dict(self.state.properties)
            return data

    def snapshot_did(self) -> str | None:
        with self._lock:
            return self.state.did
