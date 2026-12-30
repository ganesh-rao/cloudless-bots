"""Battery, status, and consumable sensors."""

from __future__ import annotations

from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import PERCENTAGE, EntityCategory, UnitOfArea, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN
from .coordinator import CloudlessBotsCoordinator
from .entity import CloudlessBotsEntity

UNIT_MAP = {
    "%": PERCENTAGE,
    "min": UnitOfTime.MINUTES,
    "m²": UnitOfArea.SQUARE_METERS,
}


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator: CloudlessBotsCoordinator = hass.data[DOMAIN][entry.entry_id]
    sensors = coordinator.catalog.get("sensors") or []
    entities = [
        CloudlessBotsSensor(
            coordinator,
            item["key"],
            item["name"],
            item.get("unit"),
            item.get("device_class"),
            item.get("icon"),
            item.get("entity_category"),
        )
        for item in sensors
    ]
    entities.extend(
        [
            CloudlessScheduleSensor(coordinator),
            CloudlessHistorySensor(coordinator),
        ]
    )
    async_add_entities(entities)


class CloudlessBotsSensor(CloudlessBotsEntity, SensorEntity):
    def __init__(
        self,
        coordinator: CloudlessBotsCoordinator,
        key: str,
        name: str,
        unit: str | None,
        device_class: str | None,
        icon: str | None = None,
        entity_category: str | None = None,
    ) -> None:
        super().__init__(coordinator, key, name)
        self._attr_native_unit_of_measurement = UNIT_MAP.get(unit, unit)
        if device_class == "battery":
            self._attr_device_class = SensorDeviceClass.BATTERY
        if icon:
            self._attr_icon = icon
        if entity_category == "diagnostic":
            self._attr_entity_category = EntityCategory.DIAGNOSTIC

    @property
    def native_value(self) -> Any:
        return self.status.get(self._key)


class CloudlessScheduleSensor(CloudlessBotsEntity, SensorEntity):
    def __init__(self, coordinator: CloudlessBotsCoordinator) -> None:
        super().__init__(coordinator, "schedules", "Cleaning Schedule")
        self._attr_icon = "mdi:calendar-clock"

    @property
    def native_value(self) -> Any:
        return len(self.status.get("schedules") or [])

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"schedules": self.status.get("schedules") or []}


class CloudlessHistorySensor(CloudlessBotsEntity, SensorEntity):
    def __init__(self, coordinator: CloudlessBotsCoordinator) -> None:
        super().__init__(coordinator, "history", "Cleaning History")
        self._attr_icon = "mdi:history"

    @property
    def native_value(self) -> Any:
        history = self.status.get("history") or {}
        return history.get("cleaning_count") or len(history.get("sessions") or [])

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        history = self.status.get("history") or {}
        return {
            "sessions": history.get("sessions") or [],
            "last_cleaning_time": history.get("last_cleaning_time"),
            "total_cleaning_time": history.get("total_cleaning_time"),
            "total_cleaned_area": history.get("total_cleaned_area"),
            "first_cleaning_date": history.get("first_cleaning_date"),
        }
