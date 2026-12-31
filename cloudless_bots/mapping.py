"""MIoT property, action, and Home Assistant entity catalog for L10s Ultra Gen 2."""

from __future__ import annotations

from typing import Any

from .models import PRODUCT_NAME, list_supported_models


# Properties that should never be copied into Home Assistant attributes.
SENSITIVE_PROPERTIES = {
    "1.5",
    "4.14",
    "99.14",
    "99.17",
    "99.31",
    "99.98",
}

# Write-only, huge, or camera-stream properties skipped during polling.
SKIP_POLL = {
    (4, 15),  # remote control
    (6, 1),  # live map blob
    (6, 2),  # frame info
    (7, 4),  # voice change
    (14, 5),  # public key
    (10001, 1),
    (10001, 2),
    (10001, 4),
    (10001, 5),
    (10001, 6),
    (10001, 7),
    (10001, 9),
    (10001, 10),
    (10001, 11),
    (10001, 99),
}

POLL_PROPERTIES: list[tuple[int, int]] = [
    (2, 1),
    (2, 2),
    (3, 1),
    (3, 2),
    (3, 3),
    (4, 1),
    (4, 2),
    (4, 3),
    (4, 4),
    (4, 5),
    (4, 6),
    (4, 7),
    (4, 8),
    (4, 11),
    (4, 12),
    (4, 16),
    (4, 17),
    (4, 18),
    (4, 20),
    (4, 21),
    (4, 22),
    (4, 23),
    (4, 25),
    (4, 26),
    (4, 27),
    (4, 28),
    (4, 29),
    (4, 31),
    (4, 32),
    (4, 33),
    (4, 34),
    (4, 35),
    (4, 36),
    (4, 37),
    (4, 38),
    (4, 40),
    (4, 41),
    (4, 45),
    (4, 46),
    (4, 49),
    (4, 50),
    (4, 51),
    (4, 52),
    (4, 53),
    (4, 58),
    (4, 63),
    (4, 64),
    (4, 83),
    (5, 1),
    (5, 2),
    (5, 3),
    (5, 4),
    (6, 3),
    (6, 4),
    (6, 6),
    (6, 7),
    (6, 8),
    (7, 1),
    (8, 1),
    (8, 2),
    (9, 1),
    (9, 2),
    (10, 1),
    (10, 2),
    (11, 1),
    (11, 2),
    (12, 1),
    (12, 2),
    (12, 3),
    (12, 4),
    (15, 1),
    (15, 2),
    (15, 3),
    (15, 5),
    (16, 1),
    (16, 2),
    (17, 1),
    (17, 2),
    (18, 1),
    (18, 2),
    (19, 1),
    (19, 2),
    (20, 1),
    (20, 2),
    (27, 1),
    (27, 2),
    (27, 3),
    (27, 4),
    (28, 1),
    (28, 2),
    (30, 1),
    (30, 2),
    (99, 17),
]

CORE_PROPERTIES: list[tuple[int, int]] = [
    (2, 1),
    (2, 2),
    (3, 1),
    (3, 2),
    (4, 1),
    (4, 2),
    (4, 3),
    (4, 4),
    (4, 5),
    (4, 7),
    (4, 23),
    (4, 25),
    (4, 63),
    (15, 5),
    (28, 1),
]

ACTIONS = {
    "start": (2, 1),
    "pause": (2, 2),
    "dock": (3, 1),
    "start_custom": (4, 1),
    "stop": (4, 2),
    "clear_warning": (4, 3),
    "wash": (4, 4),
    "request_map": (6, 1),
    "update_map": (6, 2),
    "locate": (7, 1),
    "delete_schedule": (8, 1),
    "reset_main_brush": (9, 1),
    "reset_side_brush": (10, 1),
    "reset_filter": (11, 1),
    "auto_empty": (15, 1),
    "reset_sensor": (16, 1),
    "reset_tank_filter": (17, 1),
    "reset_mop_pad": (18, 1),
    "reset_silver_ion": (19, 1),
    "reset_detergent": (20, 1),
    "reset_wheel": (30, 1),
}

STATE_NAMES = {
    1: "cleaning",
    2: "idle",
    3: "paused",
    4: "error",
    5: "returning",
    6: "charging",
    7: "mopping",
    8: "drying",
    9: "washing",
    10: "returning_to_wash",
    11: "mapping",
    12: "cleaning",
    13: "charging_completed",
    14: "updating",
    15: "summon_clean",
    16: "station_reset",
    17: "returning_install_mop",
    18: "returning_remove_mop",
    19: "water_check",
    20: "adding_water",
    21: "washing_paused",
    22: "auto_emptying",
    23: "remote_control",
    24: "smart_charging",
    25: "second_cleaning",
    27: "spot_cleaning",
    28: "returning_auto_empty",
}

HA_ACTIVITY = {
    1: "cleaning",
    2: "idle",
    3: "paused",
    4: "error",
    5: "returning",
    6: "docked",
    7: "cleaning",
    8: "docked",
    9: "docked",
    10: "returning",
    11: "cleaning",
    12: "cleaning",
    13: "docked",
    14: "idle",
    15: "cleaning",
    17: "returning",
    18: "returning",
    21: "paused",
    22: "docked",
    25: "cleaning",
    27: "cleaning",
    28: "returning",
}

SUCTION_LEVELS = {
    0: "Quiet",
    1: "Standard",
    2: "Strong",
    3: "Turbo",
}

WATER_VOLUMES = {
    1: "Low",
    2: "Medium",
    3: "High",
}

CLEANING_MODES = {
    0: "Sweeping",
    1: "Mopping",
    2: "Sweeping and mopping",
    3: "Mopping after sweeping",
}

CARPET_SENSITIVITY = {
    1: "Low",
    2: "Medium",
    3: "High",
}

CARPET_CLEANING = {
    0: "Not set",
    1: "Avoidance",
    2: "Adaptation",
    3: "Remove mop",
    4: "Adaptation without route",
    5: "Vacuum and mop",
    6: "Ignore",
    7: "Cross",
}

TASK_STATUS = {
    0: "completed",
    1: "auto_cleaning",
    2: "zone_cleaning",
    3: "segment_cleaning",
    4: "spot_cleaning",
    5: "fast_mapping",
    6: "auto_cleaning_paused",
}

SELF_WASH_STATUS = {
    0: "idle",
    1: "washing",
    2: "drying",
    3: "returning",
    4: "paused",
}

AUTO_EMPTY_STATUS = {
    0: "idle",
    1: "active",
    2: "not_performed",
    3: "returning",
}

ERROR_NAMES = {
    0: "none",
    1: "drop",
    2: "cliff",
    3: "bumper",
    8: "dust_box",
    12: "main_brush",
    13: "side_brush",
    14: "fan",
    19: "charger",
    20: "battery_low",
    47: "blocked",
    48: "lds",
    54: "edge",
    55: "carpet",
    68: "remove_mop",
    69: "mop_removed",
    101: "bin_full",
    105: "water_tank",
    106: "dirty_water_tank",
    111: "mop_pad",
}

ROOM_TYPES = {
    0: "Room",
    1: "Living Room",
    2: "Primary Bedroom",
    3: "Study",
    4: "Kitchen",
    5: "Dining Hall",
    6: "Bathroom",
    7: "Balcony",
    8: "Corridor",
    9: "Utility Room",
    10: "Closet",
    11: "Meeting Room",
    12: "Office",
    13: "Fitness Area",
    14: "Recreation Area",
    15: "Secondary Bedroom",
}

SWITCHES = [
    {"key": "resume_cleaning", "name": "Resume Cleaning", "property": "4.11"},
    {"key": "carpet_boost", "name": "Carpet Boost", "property": "4.12"},
    {"key": "obstacle_avoidance", "name": "Obstacle Avoidance", "property": "4.21"},
    {"key": "customized_cleaning", "name": "Customized Cleaning", "property": "4.26"},
    {"key": "child_lock", "name": "Child Lock", "property": "4.27"},
    {"key": "tight_mopping", "name": "Tight Mopping", "property": "4.29"},
    {"key": "y_clean", "name": "Y-shaped Mopping", "property": "4.31"},
    {"key": "water_electrolysis", "name": "Water Electrolysis", "property": "4.32"},
    {"key": "carpet_recognition", "name": "Carpet Recognition", "property": "4.33"},
    {"key": "self_clean", "name": "Auto Mop Wash", "property": "4.34"},
    {"key": "auto_add_detergent", "name": "Auto Add Detergent", "property": "4.37"},
    {"key": "auto_mount_mop", "name": "Auto Mount Mop", "property": "4.45"},
    {"key": "intelligent_recognition", "name": "Intelligent Recognition", "property": "4.49"},
    {"key": "auto_water_refilling", "name": "Auto Water Refilling", "property": "4.51"},
    {"key": "dnd", "name": "Do Not Disturb", "property": "5.1"},
    {"key": "multi_floor_map", "name": "Multi-floor Map", "property": "6.7"},
    {"key": "auto_dust_collecting", "name": "Auto Empty", "property": "15.1"},
    {"key": "clean_carpets_first", "name": "Clean Carpets First", "property": "28.2"},
]

SELECTS = [
    {
        "key": "suction_level",
        "name": "Suction Level",
        "property": "4.4",
        "options": SUCTION_LEVELS,
    },
    {
        "key": "water_volume",
        "name": "Water Volume",
        "property": "4.5",
        "options": WATER_VOLUMES,
    },
    {
        "key": "cleaning_mode",
        "name": "Cleaning Mode",
        "property": "4.23",
        "options": CLEANING_MODES,
    },
    {
        "key": "carpet_sensitivity",
        "name": "Carpet Sensitivity",
        "property": "4.28",
        "options": CARPET_SENSITIVITY,
    },
    {
        "key": "carpet_cleaning",
        "name": "Carpet Cleaning",
        "property": "4.36",
        "options": CARPET_CLEANING,
    },
    {
        "key": "drying_time",
        "name": "Drying Time",
        "property": "4.40",
        "options": {2: "2 hours", 3: "3 hours", 4: "4 hours"},
    },
    {
        "key": "mop_wash_level",
        "name": "Mop Wash Level",
        "property": "4.46",
        "options": {0: "Water saving", 1: "Daily", 2: "Deep"},
    },
    {
        "key": "auto_empty_frequency",
        "name": "Auto Empty Frequency",
        "property": "15.2",
        "options": {1: "Every clean", 2: "Every 2 cleans", 3: "Every 3 cleans"},
    },
]

NUMBERS = [
    {"key": "volume", "name": "Volume", "property": "7.1", "min": 0, "max": 100, "step": 1},
    {"key": "wetness_level", "name": "Mop Wetness", "property": "28.1", "min": 1, "max": 32, "step": 1},
    {
        "key": "mop_cleaning_remainder",
        "name": "Mop Wash Reminder",
        "property": "4.16",
        "min": 0,
        "max": 100,
        "step": 1,
    },
]

BUTTONS = [
    {"key": "locate", "name": "Locate", "action": "locate"},
    {"key": "clear_warning", "name": "Clear Warning", "action": "clear_warning"},
    {"key": "wash_mops", "name": "Wash Mops", "action": "wash"},
    {"key": "dry_mops", "name": "Dry Mops", "action": "dry"},
    {"key": "stop_drying", "name": "Stop Drying", "action": "stop_dry"},
    {"key": "auto_empty", "name": "Empty Dustbin", "action": "auto_empty"},
    {"key": "request_map", "name": "Refresh Map", "action": "request_map"},
    {"key": "reset_main_brush", "name": "Reset Main Brush", "action": "reset_main_brush"},
    {"key": "reset_side_brush", "name": "Reset Side Brush", "action": "reset_side_brush"},
    {"key": "reset_filter", "name": "Reset Filter", "action": "reset_filter"},
    {"key": "reset_sensor", "name": "Reset Sensors", "action": "reset_sensor"},
]

SENSORS = [
    {"key": "battery", "name": "Battery", "unit": "%", "device_class": "battery", "icon": "mdi:battery"},
    {"key": "state", "name": "State", "icon": "mdi:robot-vacuum"},
    {"key": "error", "name": "Error", "icon": "mdi:alert-circle-outline"},
    {"key": "cleaning_time", "name": "Cleaning Time", "unit": "min", "icon": "mdi:timer-outline"},
    {"key": "cleaned_area", "name": "Cleaned Area", "unit": "m²", "icon": "mdi:texture-box"},
    {"key": "cleaning_progress", "name": "Cleaning Progress", "unit": "%", "icon": "mdi:progress-clock"},
    {"key": "drying_progress", "name": "Drying Progress", "unit": "%", "icon": "mdi:fan"},
    {"key": "task_status", "name": "Task Status", "icon": "mdi:clipboard-text-outline"},
    {"key": "station_status", "name": "Station Status", "icon": "mdi:home-import-outline"},
    {"key": "auto_empty_status", "name": "Auto Empty Status", "icon": "mdi:delete-empty-outline"},
    {"key": "main_brush_life", "name": "Main Brush Life", "unit": "%", "icon": "mdi:brush", "entity_category": "diagnostic"},
    {"key": "side_brush_life", "name": "Side Brush Life", "unit": "%", "icon": "mdi:brush-outline", "entity_category": "diagnostic"},
    {"key": "filter_life", "name": "Filter Life", "unit": "%", "icon": "mdi:air-filter", "entity_category": "diagnostic"},
    {"key": "sensor_life", "name": "Sensor Life", "unit": "%", "icon": "mdi:leak", "entity_category": "diagnostic"},
    {"key": "mop_pad_life", "name": "Mop Pad Life", "unit": "%", "icon": "mdi:water-outline", "entity_category": "diagnostic"},
    {"key": "tank_filter_life", "name": "Tank Filter Life", "unit": "%", "icon": "mdi:water-pump", "entity_category": "diagnostic"},
    {"key": "silver_ion_life", "name": "Silver-ion Life", "unit": "%", "icon": "mdi:shimmer", "entity_category": "diagnostic"},
    {"key": "detergent_life", "name": "Detergent Life", "unit": "%", "icon": "mdi:bottle-tonic-outline", "entity_category": "diagnostic"},
    {"key": "wheel_life", "name": "Wheel Life", "unit": "%", "icon": "mdi:tire", "entity_category": "diagnostic"},
    {"key": "total_cleaning_time", "name": "Total Cleaning Time", "unit": "min", "icon": "mdi:history", "entity_category": "diagnostic"},
    {"key": "cleaning_count", "name": "Cleaning Count", "icon": "mdi:counter", "entity_category": "diagnostic"},
    {"key": "total_cleaned_area", "name": "Total Cleaned Area", "unit": "m²", "icon": "mdi:map-outline", "entity_category": "diagnostic"},
    {"key": "firmware", "name": "Firmware", "icon": "mdi:chip", "entity_category": "diagnostic"},
]

AUTO_SWITCH_KEYS = {
    "LessColl": "collision_avoidance",
    "FillinLight": "fill_light",
    "AutoDry": "auto_drying",
    "StainIdentify": "stain_avoidance",
    "SmartHost": "cleangenius",
    "MeticulousTwist": "wider_corner_coverage",
    "MaterialDirectionClean": "floor_direction_cleaning",
    "PetPartClean": "pet_focused_cleaning",
    "SmartAutoMop": "auto_recleaning",
    "SmartAutoWash": "auto_rewashing",
    "MopScalable": "mop_pad_swing",
    "SmartCharge": "auto_charging",
    "SuctionMax": "max_suction_power",
    "SmartDrying": "smart_drying",
    "HotWash": "hot_washing",
    "UVLight": "uv_sterilization",
    "CleanRoute": "cleaning_route",
    "CarpetFineClean": "intensive_carpet_cleaning",
    "SuperWash": "ultra_clean_mode",
    "MopExtrSwitch": "mop_extend",
    "SbrushExtrSwitch": "side_reach",
}

AI_BITS = {
    "ai_furniture_detection": 1,
    "ai_obstacle_detection": 2,
    "ai_obstacle_picture": 4,
    "ai_fluid_detection": 8,
    "ai_pet_detection": 16,
    "ai_obstacle_image_upload": 32,
}


def catalog() -> dict[str, Any]:
    auto_switches = [
        {"key": key, "name": key.replace("_", " ").title(), "auto_switch": raw}
        for raw, key in AUTO_SWITCH_KEYS.items()
    ]
    ai_switches = [
        {"key": key, "name": key.replace("_", " ").title(), "ai_bit": bit}
        for key, bit in AI_BITS.items()
    ]
    return {
        "switches": SWITCHES + auto_switches + ai_switches,
        "selects": SELECTS,
        "numbers": NUMBERS,
        "buttons": BUTTONS,
        "sensors": SENSORS,
        "suction_levels": SUCTION_LEVELS,
        "cleaning_modes": CLEANING_MODES,
        "water_volumes": WATER_VOLUMES,
        "models": list_supported_models(),
        "product_name": PRODUCT_NAME,
    }


def named_status(properties: dict[str, Any], extra: dict[str, Any] | None = None) -> dict[str, Any]:
    extra = extra or {}
    suction = properties.get("4.4")
    water = properties.get("4.5")
    mode = properties.get("4.23")
    error = properties.get("2.2")
    wetness = properties.get("28.1")
    auto_switch = _parse_auto_switch(properties.get("4.50"))
    ai_value = properties.get("4.22")
    named = {
        "cleaning_time": properties.get("4.2"),
        "cleaned_area": properties.get("4.3"),
        "suction_level": suction,
        "suction_level_name": SUCTION_LEVELS.get(suction),
        "water_volume": water,
        "water_volume_name": WATER_VOLUMES.get(water),
        "cleaning_mode": mode,
        "cleaning_mode_name": CLEANING_MODES.get(mode),
        "task_status": TASK_STATUS.get(properties.get("4.7"), properties.get("4.7")),
        "cleaning_progress": properties.get("4.63"),
        "drying_progress": properties.get("4.64"),
        "station_status": SELF_WASH_STATUS.get(properties.get("4.25"), properties.get("4.25")),
        "auto_empty_status": AUTO_EMPTY_STATUS.get(properties.get("15.5"), properties.get("15.5")),
        "error": ERROR_NAMES.get(error, error),
        "wetness_level": wetness,
        "volume": properties.get("7.1"),
        "dnd": properties.get("5.1"),
        "dnd_start": properties.get("5.2"),
        "dnd_end": properties.get("5.3"),
        "schedule": properties.get("8.2"),
        "timezone": properties.get("8.1"),
        "main_brush_life": properties.get("9.2"),
        "side_brush_life": properties.get("10.2"),
        "filter_life": properties.get("11.1"),
        "sensor_life": properties.get("16.1"),
        "tank_filter_life": properties.get("17.1"),
        "mop_pad_life": properties.get("18.1"),
        "silver_ion_life": properties.get("19.2"),
        "detergent_life": properties.get("20.1"),
        "wheel_life": properties.get("30.2"),
        "total_cleaning_time": properties.get("12.2"),
        "cleaning_count": properties.get("12.3"),
        "total_cleaned_area": properties.get("12.4"),
        "first_cleaning_date": properties.get("12.1"),
        "water_tank": properties.get("4.6"),
        "mop_pad_installed": properties.get("4.53"),
        "auto_switch": auto_switch,
        "ai_detection": ai_value,
        "fan_speed": SUCTION_LEVELS.get(suction),
        "fan_speed_list": list(SUCTION_LEVELS.values()),
    }
    named.update(extra)
    return named


def public_properties(properties: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in properties.items() if key not in SENSITIVE_PROPERTIES}


def _parse_auto_switch(value: Any) -> dict[str, Any]:
    if not value:
        return {}
    if isinstance(value, str):
        try:
            import json

            value = json.loads(value)
        except Exception:
            return {}
    parsed: dict[str, Any] = {}
    items = value if isinstance(value, list) else [value]
    for item in items:
        if isinstance(item, dict) and "k" in item:
            parsed[str(item["k"])] = item.get("v")
    return parsed
