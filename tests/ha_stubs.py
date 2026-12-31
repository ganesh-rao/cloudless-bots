"""Stand-ins for Home Assistant and voluptuous so integration tests can import."""

from __future__ import annotations

import sys
import types
from enum import IntEnum, IntFlag
from typing import Any


def install() -> None:
    if getattr(sys.modules.get("homeassistant"), "_cloudless_stub", False):
        return

    vol = types.ModuleType("voluptuous")

    class Schema:
        def __init__(self, schema: Any, extra: Any = None) -> None:
            self.schema = schema
            self.extra = extra

    class Required:
        def __init__(self, key: Any, default: Any = None) -> None:
            self.key = key
            self.default = default

        def __hash__(self) -> int:
            return hash(self.key)

        def __eq__(self, other: object) -> bool:
            return self.key == other

    class Optional:
        def __init__(self, key: Any, default: Any = None) -> None:
            self.key = key
            self.default = default

        def __hash__(self) -> int:
            return hash(self.key)

        def __eq__(self, other: object) -> bool:
            return self.key == other

    def All(*validators: Any) -> tuple[Any, ...]:
        return validators

    class Coerce:
        def __init__(self, typ: Any) -> None:
            self.typ = typ

    vol.Schema = Schema
    vol.Required = Required
    vol.Optional = Optional
    vol.All = All
    vol.Coerce = Coerce
    sys.modules["voluptuous"] = vol

    def module(name: str) -> types.ModuleType:
        mod = types.ModuleType(name)
        sys.modules[name] = mod
        return mod

    ha = module("homeassistant")
    ha._cloudless_stub = True

    components = module("homeassistant.components")
    frontend = module("homeassistant.components.frontend")
    http = module("homeassistant.components.http")
    vacuum = module("homeassistant.components.vacuum")
    camera = module("homeassistant.components.camera")
    sensor = module("homeassistant.components.sensor")
    binary_sensor = module("homeassistant.components.binary_sensor")
    switch = module("homeassistant.components.switch")
    select = module("homeassistant.components.select")
    number = module("homeassistant.components.number")
    button = module("homeassistant.components.button")
    config_entries = module("homeassistant.config_entries")
    core = module("homeassistant.core")
    helpers = module("homeassistant.helpers")
    cv = module("homeassistant.helpers.config_validation")
    update_coordinator = module("homeassistant.helpers.update_coordinator")
    device_registry = module("homeassistant.helpers.device_registry")
    entity_platform = module("homeassistant.helpers.entity_platform")
    const = module("homeassistant.const")
    data_entry_flow = module("homeassistant.data_entry_flow")
    ha_config_entries = module("homeassistant.config_entries")

    ha.components = components
    ha.config_entries = config_entries
    ha.core = core
    ha.helpers = helpers
    ha.const = const
    components.frontend = frontend
    components.http = http
    components.vacuum = vacuum
    components.camera = camera
    components.sensor = sensor
    components.binary_sensor = binary_sensor
    components.switch = switch
    components.select = select
    components.number = number
    components.button = button
    helpers.config_validation = cv
    helpers.update_coordinator = update_coordinator
    helpers.device_registry = device_registry
    helpers.entity_platform = entity_platform

    frontend.PANELS: set[str] = set()

    def async_panel_exists(_hass: Any, path: str) -> bool:
        return path in frontend.PANELS

    def async_register_built_in_panel(_hass: Any, *_args: Any, frontend_url_path: str = "", **_kwargs: Any) -> None:
        frontend.PANELS.add(frontend_url_path)

    frontend.async_panel_exists = async_panel_exists
    frontend.async_register_built_in_panel = async_register_built_in_panel

    class StaticPathConfig:
        def __init__(self, url_path: str, path: str, cache_headers: bool) -> None:
            self.url_path = url_path
            self.path = path
            self.cache_headers = cache_headers

    http.StaticPathConfig = StaticPathConfig

    class ConfigEntry:
        def __init__(self, data: dict[str, Any] | None = None, entry_id: str = "entry1") -> None:
            self.data = data or {}
            self.entry_id = entry_id

    class ConfigFlow:
        def __init_subclass__(cls, domain: str | None = None, **kwargs: Any) -> None:
            super().__init_subclass__(**kwargs)
            cls.domain = domain

        def __init__(self) -> None:
            self.hass = None
            self.unique_id = None
            self._abort_unique = False

        async def async_set_unique_id(self, unique_id: str) -> None:
            self.unique_id = unique_id

        def _abort_if_unique_id_configured(self) -> None:
            if self._abort_unique:
                raise RuntimeError("already_configured")

        def async_create_entry(self, title: str, data: dict[str, Any]) -> dict[str, Any]:
            return {"type": "create_entry", "title": title, "data": data}

        def async_show_form(self, step_id: str, data_schema: Any, errors: dict[str, str]) -> dict[str, Any]:
            return {"type": "form", "step_id": step_id, "data_schema": data_schema, "errors": errors}

    config_entries.ConfigEntry = ConfigEntry
    config_entries.ConfigFlow = ConfigFlow
    ha_config_entries.ConfigEntry = ConfigEntry
    ha_config_entries.ConfigFlow = ConfigFlow

    class HomeAssistant:
        pass

    class ServiceCall:
        def __init__(self, data: dict[str, Any] | None = None) -> None:
            self.data = data or {}

    core.HomeAssistant = HomeAssistant
    core.ServiceCall = ServiceCall

    cv.positive_int = int
    cv.string = str
    cv.boolean = bool

    class DataUpdateCoordinator:
        def __class_getitem__(cls, _item: Any) -> type:
            return cls

        def __init__(self, hass: Any, logger: Any = None, name: str = "", update_interval: Any = None) -> None:
            self.hass = hass
            self.logger = logger
            self.name = name
            self.update_interval = update_interval
            self.data = None

        async def async_config_entry_first_refresh(self) -> None:
            self.data = await self._async_update_data()

        async def async_request_refresh(self) -> None:
            self.data = await self._async_update_data()

        async def _async_update_data(self) -> dict[str, Any]:
            return {}

    class CoordinatorEntity:
        def __class_getitem__(cls, _item: Any) -> type:
            return cls

        def __init__(self, coordinator: Any) -> None:
            self.coordinator = coordinator
            self.hass = getattr(coordinator, "hass", None)

    update_coordinator.DataUpdateCoordinator = DataUpdateCoordinator
    update_coordinator.CoordinatorEntity = CoordinatorEntity

    class DeviceInfo(dict):
        def __init__(self, **kwargs: Any) -> None:
            super().__init__(kwargs)

    device_registry.DeviceInfo = DeviceInfo
    entity_platform.AddEntitiesCallback = Any

    class VacuumActivity(IntEnum):
        CLEANING = 1
        DOCKED = 2
        IDLE = 3
        PAUSED = 4
        RETURNING = 5
        ERROR = 6

    class VacuumEntityFeature(IntFlag):
        START = 1
        PAUSE = 2
        STOP = 4
        RETURN_HOME = 8
        STATE = 16
        FAN_SPEED = 32
        LOCATE = 64
        SEND_COMMAND = 128
        CLEAN_AREA = 256

    class Segment:
        def __init__(self, id: str, name: str) -> None:
            self.id = id
            self.name = name

    class StateVacuumEntity:
        pass

    vacuum.VacuumActivity = VacuumActivity
    vacuum.VacuumEntityFeature = VacuumEntityFeature
    vacuum.Segment = Segment
    vacuum.StateVacuumEntity = StateVacuumEntity

    class Camera:
        def __init__(self) -> None:
            pass

    camera.Camera = Camera

    class SensorDeviceClass:
        BATTERY = "battery"

    class SensorEntity:
        pass

    sensor.SensorDeviceClass = SensorDeviceClass
    sensor.SensorEntity = SensorEntity

    class BinarySensorDeviceClass:
        BATTERY_CHARGING = "battery_charging"
        PROBLEM = "problem"

    class BinarySensorEntity:
        pass

    binary_sensor.BinarySensorDeviceClass = BinarySensorDeviceClass
    binary_sensor.BinarySensorEntity = BinarySensorEntity

    class SwitchEntity:
        pass

    class SelectEntity:
        pass

    class NumberEntity:
        pass

    class ButtonEntity:
        pass

    switch.SwitchEntity = SwitchEntity
    select.SelectEntity = SelectEntity
    number.NumberEntity = NumberEntity
    button.ButtonEntity = ButtonEntity

    const.PERCENTAGE = "%"
    const.EntityCategory = types.SimpleNamespace(DIAGNOSTIC="diagnostic")
    const.UnitOfArea = types.SimpleNamespace(SQUARE_METERS="m²")
    const.UnitOfTime = types.SimpleNamespace(MINUTES="min")

    data_entry_flow.FlowResult = dict


class FakeHttp:
    def __init__(self) -> None:
        self.paths: list[Any] = []
        self.error: Exception | None = None

    async def async_register_static_paths(self, paths: list[Any]) -> None:
        if self.error:
            raise self.error
        self.paths.extend(paths)


class FakeConfigEntries:
    def __init__(self) -> None:
        self.forwarded: list[Any] = []
        self.unload_ok = True

    async def async_forward_entry_setups(self, entry: Any, platforms: list[str]) -> None:
        self.forwarded.append((entry, platforms))

    async def async_unload_platforms(self, entry: Any, platforms: list[str]) -> bool:
        return self.unload_ok


class FakeServices:
    def __init__(self) -> None:
        self._handlers: dict[tuple[str, str], Any] = {}

    def has_service(self, domain: str, service: str) -> bool:
        return (domain, service) in self._handlers

    def async_register(self, domain: str, service: str, handler: Any, schema: Any = None) -> None:
        self._handlers[(domain, service)] = handler

    def async_remove(self, domain: str, service: str) -> None:
        self._handlers.pop((domain, service), None)

    async def async_call(self, domain: str, service: str, data: dict[str, Any]) -> None:
        from homeassistant.core import ServiceCall

        await self._handlers[(domain, service)](ServiceCall(data))


class FakeHass:
    def __init__(self) -> None:
        self.data: dict[str, Any] = {}
        self.http = FakeHttp()
        self.config_entries = FakeConfigEntries()
        self.services = FakeServices()

    async def async_add_executor_job(self, func: Any, *args: Any) -> Any:
        return func(*args)
