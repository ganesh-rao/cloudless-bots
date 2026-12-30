"""Robot and station setting switches."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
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
    entities = []
    for item in coordinator.catalog.get("switches") or []:
        entities.append(CloudlessBotsSwitch(coordinator, item))
    async_add_entities(entities)


class CloudlessBotsSwitch(CloudlessBotsEntity, SwitchEntity):
    def __init__(self, coordinator: CloudlessBotsCoordinator, item: dict[str, Any]) -> None:
        super().__init__(coordinator, item["key"], item["name"])
        self._item = item

    @property
    def available(self) -> bool:
        if not super().available:
            return False
        return self._current() is not None

    @property
    def is_on(self) -> bool | None:
        value = self._current()
        if value is None:
            return None
        if isinstance(value, bool):
            return value
        try:
            return int(value) > 0
        except (TypeError, ValueError):
            return bool(value)

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._set(1)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._set(0)

    def _current(self) -> Any:
        if "property" in self._item:
            return self.properties.get(self._item["property"])
        if "auto_switch" in self._item:
            return (self.status.get("auto_switch") or {}).get(self._item["auto_switch"])
        if "ai_bit" in self._item:
            value = self.status.get("ai_detection")
            if value is None:
                return None
            return 1 if int(value) & int(self._item["ai_bit"]) else 0
        return None

    async def _set(self, value: int) -> None:
        api = self.coordinator.api
        if "property" in self._item:
            siid, piid = (int(part) for part in self._item["property"].split("."))
            await self.hass.async_add_executor_job(api.set_property, siid, piid, value)
        elif "auto_switch" in self._item:
            await self.hass.async_add_executor_job(api.set_auto_switch, self._item["auto_switch"], value)
        elif "ai_bit" in self._item:
            await self.hass.async_add_executor_job(api.set_ai, int(self._item["ai_bit"]), bool(value))
        await self.coordinator.async_request_refresh()
