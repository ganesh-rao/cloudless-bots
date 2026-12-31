"""Home Assistant integration for the local Cloudless Bots service."""

from __future__ import annotations

from pathlib import Path

import voluptuous as vol

from homeassistant.components.frontend import async_panel_exists, async_register_built_in_panel
from homeassistant.components.http import StaticPathConfig
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.helpers import config_validation as cv

from .api import CloudlessBotsApi
from .const import CONF_HOST, CONF_PORT, DOMAIN, PLATFORMS
from .coordinator import CloudlessBotsCoordinator

PANEL_FILE = "/cloudless_bots_panel/cloudless-map-panel.js"
PANEL_URL = PANEL_FILE + "?v=0.7.3"
PANEL_PATH = "cloudless-map"

SERVICE_ZONES = "set_restricted_zones"
SERVICE_MERGE = "merge_rooms"
SERVICE_SPLIT = "split_room"
SERVICE_RENAME = "rename_room"
SERVICE_SAVE_SCHEDULE = "save_schedule"
SERVICE_DELETE_SCHEDULE = "delete_schedule"


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    api = CloudlessBotsApi(entry.data[CONF_HOST], entry.data[CONF_PORT])
    coordinator = CloudlessBotsCoordinator(hass, api)
    await coordinator.async_config_entry_first_refresh()
    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    await _async_register_panel(hass)
    _async_register_services(hass)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        hass.data[DOMAIN].pop(entry.entry_id, None)
        if not hass.data[DOMAIN]:
            for service in (
                SERVICE_ZONES,
                SERVICE_MERGE,
                SERVICE_SPLIT,
                SERVICE_RENAME,
                SERVICE_SAVE_SCHEDULE,
                SERVICE_DELETE_SCHEDULE,
            ):
                if hass.services.has_service(DOMAIN, service):
                    hass.services.async_remove(DOMAIN, service)
    return unloaded


async def _async_register_panel(hass: HomeAssistant) -> None:
    panel_js = Path(__file__).parent / "frontend" / "cloudless-map-panel.js"
    try:
        await hass.http.async_register_static_paths(
            [StaticPathConfig(PANEL_FILE, str(panel_js), False)]
        )
    except RuntimeError as err:
        if "already registered" not in str(err):
            raise
    if not async_panel_exists(hass, PANEL_PATH):
        async_register_built_in_panel(
            hass,
            "custom",
            sidebar_title="Cloudless Map",
            sidebar_icon="mdi:robot-vacuum",
            frontend_url_path=PANEL_PATH,
            require_admin=False,
            config={
                "_panel_custom": {
                    "name": "cloudless-map-panel",
                    "embed_iframe": False,
                    "trust_external": False,
                    "module_url": PANEL_URL,
                }
            },
        )


def _coordinator(hass: HomeAssistant) -> CloudlessBotsCoordinator:
    entries = hass.data.get(DOMAIN) or {}
    if not entries:
        raise RuntimeError("Cloudless Bots is not loaded")
    return next(iter(entries.values()))


def _async_register_services(hass: HomeAssistant) -> None:
    if hass.services.has_service(DOMAIN, SERVICE_ZONES):
        return

    async def handle_zones(call: ServiceCall) -> None:
        coordinator = _coordinator(hass)
        payload = {
            key: call.data[key]
            for key in ("walls", "zones", "no_mops")
            if key in call.data
        }
        await hass.async_add_executor_job(coordinator.api.command, "/map/zones", payload)
        await coordinator.async_request_refresh()

    async def handle_merge(call: ServiceCall) -> None:
        coordinator = _coordinator(hass)
        await hass.async_add_executor_job(
            coordinator.api.command, "/map/merge", {"rooms": list(call.data["rooms"])}
        )
        await coordinator.async_request_refresh()

    async def handle_split(call: ServiceCall) -> None:
        coordinator = _coordinator(hass)
        await hass.async_add_executor_job(
            coordinator.api.command,
            "/map/split",
            {"room": int(call.data["room"]), "line": list(call.data["line"])},
        )
        await coordinator.async_request_refresh()

    async def handle_rename(call: ServiceCall) -> None:
        coordinator = _coordinator(hass)
        payload = {"room": int(call.data["room"])}
        if "name" in call.data:
            payload["name"] = call.data["name"]
        if "type" in call.data:
            payload["type"] = call.data["type"]
        await hass.async_add_executor_job(coordinator.api.command, "/map/rename", payload)
        await coordinator.async_request_refresh()

    async def handle_save_schedule(call: ServiceCall) -> None:
        coordinator = _coordinator(hass)
        await hass.async_add_executor_job(coordinator.api.command, "/schedule", dict(call.data))
        await coordinator.async_request_refresh()

    async def handle_delete_schedule(call: ServiceCall) -> None:
        coordinator = _coordinator(hass)
        await hass.async_add_executor_job(
            coordinator.api.command, "/schedule/delete", {"id": int(call.data["id"])}
        )
        await coordinator.async_request_refresh()

    hass.services.async_register(
        DOMAIN,
        SERVICE_ZONES,
        handle_zones,
        schema=vol.Schema(
            {
                vol.Optional("walls"): list,
                vol.Optional("zones"): list,
                vol.Optional("no_mops"): list,
            }
        ),
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_MERGE,
        handle_merge,
        schema=vol.Schema({vol.Required("rooms"): vol.All(list, [cv.positive_int])}),
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_SPLIT,
        handle_split,
        schema=vol.Schema(
            {
                vol.Required("room"): cv.positive_int,
                vol.Required("line"): vol.All(list, [vol.Coerce(int)]),
            }
        ),
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_RENAME,
        handle_rename,
        schema=vol.Schema(
            {
                vol.Required("room"): cv.positive_int,
                vol.Optional("name"): cv.string,
                vol.Optional("type"): vol.Coerce(int),
            }
        ),
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_SAVE_SCHEDULE,
        handle_save_schedule,
        schema=vol.Schema(
            {
                vol.Optional("id"): vol.Coerce(int),
                vol.Optional("enabled"): cv.boolean,
                vol.Required("time"): cv.string,
                vol.Optional("repeats"): cv.string,
                vol.Optional("once"): cv.boolean,
                vol.Optional("rooms"): list,
                vol.Optional("suction_level"): vol.Coerce(int),
                vol.Optional("water_volume"): vol.Coerce(int),
                vol.Optional("map_id"): vol.Coerce(int),
            }
        ),
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_DELETE_SCHEDULE,
        handle_delete_schedule,
        schema=vol.Schema({vol.Required("id"): vol.Coerce(int)}),
    )
