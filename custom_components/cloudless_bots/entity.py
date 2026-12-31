"""Base entity for Cloudless Bots."""

from __future__ import annotations

from typing import Any

from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import CloudlessBotsCoordinator


class CloudlessBotsEntity(CoordinatorEntity[CloudlessBotsCoordinator]):
    _attr_has_entity_name = True

    def __init__(self, coordinator: CloudlessBotsCoordinator, key: str, name: str) -> None:
        super().__init__(coordinator)
        self._key = key
        self._attr_name = name
        self._attr_unique_id = f"cloudless_bots_{key}"

    @property
    def available(self) -> bool:
        return bool(self.coordinator.data and self.coordinator.data.get("online"))

    @property
    def status(self) -> dict[str, Any]:
        return self.coordinator.data or {}

    @property
    def properties(self) -> dict[str, Any]:
        return self.status.get("properties") or {}

    @property
    def device_info(self) -> DeviceInfo:
        return DeviceInfo(
            identifiers={(DOMAIN, "cloudless_bots")},
            name="Dreame",
            manufacturer="Dreame",
            model=self.status.get("product_name") or self.status.get("model") or "L10s Ultra Gen 2",
            sw_version=self.status.get("firmware"),
        )
