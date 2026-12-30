"""Station, locate, and consumable reset buttons."""

from __future__ import annotations

from typing import Any

from homeassistant.components.button import ButtonEntity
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
        [CloudlessBotsButton(coordinator, item) for item in coordinator.catalog.get("buttons") or []]
    )


class CloudlessBotsButton(CloudlessBotsEntity, ButtonEntity):
    def __init__(self, coordinator: CloudlessBotsCoordinator, item: dict[str, Any]) -> None:
        super().__init__(coordinator, item["key"], item["name"])
        self._action = item["action"]
        self._attr_icon = {
            "locate": "mdi:map-marker-radius",
            "clear_warning": "mdi:alert-remove-outline",
            "wash": "mdi:water",
            "dry": "mdi:fan",
            "stop_dry": "mdi:fan-off",
            "auto_empty": "mdi:delete-empty",
            "request_map": "mdi:map-sync",
        }.get(self._action, "mdi:backup-restore")

    async def async_press(self) -> None:
        path = f"/{self._action}"
        await self.hass.async_add_executor_job(self.coordinator.api.command, path)
        await self.coordinator.async_request_refresh()
