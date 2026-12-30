"""Volume and wetness number entities."""

from __future__ import annotations

from typing import Any

from homeassistant.components.number import NumberEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN
from .coordinator import CloudlessBotsCoordinator
from .entity import CloudlessBotsEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator: CloudlessBotsCoordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities(
        [CloudlessBotsNumber(coordinator, item) for item in coordinator.catalog.get("numbers") or []]
    )


class CloudlessBotsNumber(CloudlessBotsEntity, NumberEntity):
    def __init__(self, coordinator: CloudlessBotsCoordinator, item: dict[str, Any]) -> None:
        super().__init__(coordinator, item["key"], item["name"])
        self._item = item
        self._attr_native_min_value = float(item.get("min", 0))
        self._attr_native_max_value = float(item.get("max", 100))
        self._attr_native_step = float(item.get("step", 1))

    @property
    def available(self) -> bool:
        if not super().available:
            return False
        return self.native_value is not None

    @property
    def native_value(self) -> float | None:
        value = self.properties.get(self._item["property"])
        if value is None:
            value = self.status.get(self._item["key"])
        if value is None:
            return None
        return float(value)

    async def async_set_native_value(self, value: float) -> None:
        siid, piid = (int(part) for part in self._item["property"].split("."))
        await self.hass.async_add_executor_job(self.coordinator.api.set_property, siid, piid, int(value))
        await self.coordinator.async_request_refresh()
