"""Charging and problem binary sensors."""

from __future__ import annotations

from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity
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
        [
            DreameChargingSensor(coordinator),
            DreameProblemSensor(coordinator),
        ]
    )


class DreameChargingSensor(CloudlessBotsEntity, BinarySensorEntity):
    _attr_device_class = BinarySensorDeviceClass.BATTERY_CHARGING

    def __init__(self, coordinator: CloudlessBotsCoordinator) -> None:
        super().__init__(coordinator, "charging", "Charging")

    @property
    def is_on(self) -> bool:
        return self.status.get("charging_status") in {1, 3} or self.status.get("state") in {
            "charging",
            "charging_completed",
        }


class DreameProblemSensor(CloudlessBotsEntity, BinarySensorEntity):
    _attr_device_class = BinarySensorDeviceClass.PROBLEM

    def __init__(self, coordinator: CloudlessBotsCoordinator) -> None:
        super().__init__(coordinator, "problem", "Problem")

    @property
    def is_on(self) -> bool:
        error = self.status.get("error_code")
        return bool(error)
