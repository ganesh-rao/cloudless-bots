"""Vacuum entity for Apple Home and Home Assistant."""

from __future__ import annotations

from typing import Any

from homeassistant.components.vacuum import (
    Segment,
    StateVacuumEntity,
    VacuumActivity,
    VacuumEntityFeature,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN
from .coordinator import CloudlessBotsCoordinator
from .entity import CloudlessBotsEntity

ACTIVITY_MAP = {
    "cleaning": VacuumActivity.CLEANING,
    "docked": VacuumActivity.DOCKED,
    "idle": VacuumActivity.IDLE,
    "paused": VacuumActivity.PAUSED,
    "returning": VacuumActivity.RETURNING,
    "error": VacuumActivity.ERROR,
}


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator: CloudlessBotsCoordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities([CloudlessBotsVacuum(coordinator)])


class CloudlessBotsVacuum(CloudlessBotsEntity, StateVacuumEntity):
    _attr_name = None
    _attr_supported_features = (
        VacuumEntityFeature.START
        | VacuumEntityFeature.PAUSE
        | VacuumEntityFeature.STOP
        | VacuumEntityFeature.RETURN_HOME
        | VacuumEntityFeature.STATE
        | VacuumEntityFeature.FAN_SPEED
        | VacuumEntityFeature.LOCATE
        | VacuumEntityFeature.SEND_COMMAND
        | VacuumEntityFeature.CLEAN_AREA
    )

    def __init__(self, coordinator: CloudlessBotsCoordinator) -> None:
        super().__init__(coordinator, "vacuum", "Dreame")
        self._attr_unique_id = "cloudless_bots_vacuum"
        self._attr_fan_speed_list = ["Quiet", "Standard", "Strong", "Turbo"]
        self._attr_icon = "mdi:robot-vacuum"

    @property
    def activity(self) -> VacuumActivity | None:
        return ACTIVITY_MAP.get(self.status.get("activity"), VacuumActivity.IDLE)

    @property
    def fan_speed(self) -> str | None:
        return self.status.get("fan_speed")

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {
            "model": self.status.get("model"),
            "firmware": self.status.get("firmware"),
            "robot_state": self.status.get("state"),
            "battery": self.status.get("battery"),
            "error_code": self.status.get("error_code"),
            "cleaning_mode": self.status.get("cleaning_mode_name"),
            "water_volume": self.status.get("water_volume_name"),
            "wetness_level": self.status.get("wetness_level"),
            "rooms": self.status.get("rooms") or [],
        }

    async def async_get_segments(self) -> list[Segment]:
        rooms = self.status.get("rooms") or []
        return [Segment(id=str(room["id"]), name=str(room.get("name") or f"Room {room['id']}")) for room in rooms]

    async def async_clean_segments(self, segment_ids: list[str], **kwargs: Any) -> None:
        await self.hass.async_add_executor_job(
            self.coordinator.api.clean_rooms, [int(item) for item in segment_ids], 1
        )
        await self.coordinator.async_request_refresh()

    async def async_start(self) -> None:
        await self.hass.async_add_executor_job(self.coordinator.api.start)
        await self.coordinator.async_request_refresh()

    async def async_pause(self) -> None:
        await self.hass.async_add_executor_job(self.coordinator.api.pause)
        await self.coordinator.async_request_refresh()

    async def async_stop(self, **kwargs: Any) -> None:
        await self.hass.async_add_executor_job(self.coordinator.api.stop)
        await self.coordinator.async_request_refresh()

    async def async_return_to_base(self, **kwargs: Any) -> None:
        await self.hass.async_add_executor_job(self.coordinator.api.dock)
        await self.coordinator.async_request_refresh()

    async def async_locate(self, **kwargs: Any) -> None:
        await self.hass.async_add_executor_job(self.coordinator.api.locate)
        await self.coordinator.async_request_refresh()

    async def async_set_fan_speed(self, fan_speed: str, **kwargs: Any) -> None:
        await self.hass.async_add_executor_job(self.coordinator.api.set_fan_speed, fan_speed)
        await self.coordinator.async_request_refresh()

    async def async_send_command(
        self,
        command: str,
        params: dict[str, Any] | list[Any] | None = None,
        **kwargs: Any,
    ) -> None:
        payload = params if isinstance(params, dict) else {}
        if command in {"clean_rooms", "rooms", "app_segment_clean"}:
            rooms = payload.get("rooms") or payload.get("segments") or []
            await self.hass.async_add_executor_job(
                self.coordinator.api.clean_rooms, [int(item) for item in rooms], int(payload.get("repeats") or 1)
            )
        elif command in {"wash", "dry", "auto_empty", "request_map", "clear_warning"}:
            await self.hass.async_add_executor_job(self.coordinator.api.command, f"/{command}")
        await self.coordinator.async_request_refresh()
