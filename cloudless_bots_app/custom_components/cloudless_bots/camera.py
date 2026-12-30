"""Live map camera."""

from __future__ import annotations

from homeassistant.components.camera import Camera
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
    async_add_entities([CloudlessMapCamera(coordinator)])


class CloudlessMapCamera(CloudlessBotsEntity, Camera):
    _attr_name = "Map"

    def __init__(self, coordinator: CloudlessBotsCoordinator) -> None:
        CloudlessBotsEntity.__init__(self, coordinator, "map", "Map")
        Camera.__init__(self)
        self._attr_icon = "mdi:map"

    @property
    def available(self) -> bool:
        return bool(self.coordinator.data and self.coordinator.data.get("online"))

    @property
    def extra_state_attributes(self) -> dict:
        mapped = (self.status.get("map") or {}).get("map") or {}
        return {
            "map_id": mapped.get("map_id"),
            "width": mapped.get("width"),
            "height": mapped.get("height"),
            "grid_size": mapped.get("grid_size"),
            "left": mapped.get("left"),
            "top": mapped.get("top"),
            "scale": 3,
            "rooms": mapped.get("rooms") or self.status.get("rooms") or [],
            "virtual_walls": mapped.get("virtual_walls") or [],
            "no_go_zones": mapped.get("no_go_zones") or [],
            "no_mop_zones": mapped.get("no_mop_zones") or [],
        }

    async def async_camera_image(
        self, width: int | None = None, height: int | None = None
    ) -> bytes | None:
        return await self.hass.async_add_executor_job(self.coordinator.api.map_png)
