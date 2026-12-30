"""Dreame cleaning schedule encoding for property 8.2."""

from __future__ import annotations

from typing import Any


DAY_LABELS = ("Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat")


def parse_schedule(raw: Any) -> list[dict[str, Any]]:
    if not raw or raw == "":
        return []
    tasks: list[dict[str, Any]] = []
    for item in str(raw).split(";"):
        if "-" not in item:
            continue
        props = item.split("-")
        if len(props) < 9:
            continue
        try:
            task_id = int(props[0])
        except ValueError:
            continue
        repeats = props[3].zfill(7)[-7:]
        options = None if props[8] in {"", "0"} else [part for part in props[8].split(",") if part]
        tasks.append(
            {
                "id": task_id,
                "enabled": props[1] in {"1", "2"},
                "invalid": props[1] == "3",
                "time": props[2],
                "repeats": repeats,
                "days": [DAY_LABELS[index] for index, flag in enumerate(repeats) if flag == "1"],
                "once": props[4] == "0",
                "map_id": props[5],
                "suction_level": _as_int(props[6]),
                "water_volume": _as_int(props[7]),
                "rooms": [int(room) for room in options] if options else [],
                "raw": item,
            }
        )
    tasks.sort(key=lambda task: (task.get("time") or "", -int(task.get("id") or 0)))
    return tasks


def encode_task(task: dict[str, Any]) -> str:
    rooms = task.get("rooms") or []
    options = ",".join(str(int(room)) for room in rooms) if rooms else "0"
    repeats = str(task.get("repeats") or "1111111").zfill(7)[-7:]
    enabled = "1" if task.get("enabled", True) else "0"
    once = "0" if task.get("once") else "1"
    return "-".join(
        [
            str(int(task["id"])),
            enabled,
            str(task.get("time") or "09:00"),
            repeats,
            once,
            str(task.get("map_id") or "0"),
            str(int(task.get("suction_level") if task.get("suction_level") is not None else 1)),
            str(int(task.get("water_volume") if task.get("water_volume") is not None else 2)),
            options,
        ]
    )


def encode_schedule(tasks: list[dict[str, Any]]) -> str:
    return ";".join(encode_task(task) for task in tasks)


def next_schedule_id(tasks: list[dict[str, Any]]) -> int:
    used = {int(task["id"]) for task in tasks if task.get("id") is not None}
    candidate = 1
    while candidate in used:
        candidate += 1
    return candidate


def upsert_task(raw: Any, incoming: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    tasks = parse_schedule(raw)
    task = dict(incoming)
    if task.get("id") in (None, "", 0, "0"):
        task["id"] = next_schedule_id(tasks)
    else:
        task["id"] = int(task["id"])
    replaced = False
    updated: list[dict[str, Any]] = []
    for existing in tasks:
        if int(existing["id"]) == int(task["id"]):
            merged = dict(existing)
            merged.update(task)
            updated.append(merged)
            replaced = True
        else:
            updated.append(existing)
    if not replaced:
        updated.append(task)
    encoded = encode_schedule(updated)
    saved = next(item for item in parse_schedule(encoded) if int(item["id"]) == int(task["id"]))
    return encoded, saved


def remove_task(raw: Any, schedule_id: int) -> str:
    remaining = [task for task in parse_schedule(raw) if int(task["id"]) != int(schedule_id)]
    return encode_schedule(remaining)


def _as_int(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None
