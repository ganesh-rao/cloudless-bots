"""Suction, water, mode, and station selects."""

from __future__ import annotations

from typing import Any

from homeassistant.components.select import SelectEntity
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
        [CloudlessBotsSelect(coordinator, item) for item in coordinator.catalog.get("selects") or []]
    )


class CloudlessBotsSelect(CloudlessBotsEntity, SelectEntity):
    def __init__(self, coordinator: CloudlessBotsCoordinator, item: dict[str, Any]) -> None:
        super().__init__(coordinator, item["key"], item["name"])
        self._item = item
        options = item.get("options") or {}
        self._value_to_label = {int(key): str(label) for key, label in options.items()}
        self._label_to_value = {label: value for value, label in self._value_to_label.items()}
        self._attr_options = list(self._label_to_value)

    @property
    def available(self) -> bool:
        if not super().available:
            return False
        return self.properties.get(self._item["property"]) is not None

    @property
    def current_option(self) -> str | None:
        value = self.properties.get(self._item["property"])
        if value is None:
            return None
        try:
            return self._value_to_label.get(int(value), str(value))
        except (TypeError, ValueError):
            return str(value)

    async def async_select_option(self, option: str) -> None:
        value = self._label_to_value.get(option)
        if value is None:
            return
        siid, piid = (int(part) for part in self._item["property"].split("."))
        await self.hass.async_add_executor_job(self.coordinator.api.set_property, siid, piid, value)
        await self.coordinator.async_request_refresh()
