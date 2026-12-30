"""Local Dreame map upload store, decoder, and PNG renderer."""

from __future__ import annotations

import base64
import json
import struct
import threading
import time
import zlib
from pathlib import Path
from typing import Any

from .mapping import ROOM_TYPES

HEADER_SIZE = 27
ROOM_COLORS = [
    (70, 130, 180),
    (60, 179, 113),
    (218, 165, 32),
    (205, 92, 92),
    (147, 112, 219),
    (32, 178, 170),
    (210, 105, 30),
    (100, 149, 237),
    (188, 143, 143),
    (46, 139, 87),
    (176, 196, 222),
    (244, 164, 96),
    (72, 61, 139),
    (143, 188, 143),
    (219, 112, 147),
    (95, 158, 160),
]


class MapStore:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.root.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._decoded: dict[str, Any] | None = None
        self._png: bytes | None = None
        self._updated: float | None = None
        self._load_existing()

    def save_upload(self, object_name: str, payload: bytes) -> Path:
        target = self._safe_path(object_name)
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix(target.suffix + ".part")
        tmp.write_bytes(payload)
        tmp.replace(target)
        self._ingest(object_name, payload)
        return target

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            decoded = _public_map(self._decoded) if self._decoded else None
            return {
                "available": bool(decoded),
                "updated": self._updated,
                "map": decoded,
                "rooms": list(decoded.get("rooms") or []) if decoded else [],
            }

    def png(self) -> bytes | None:
        with self._lock:
            return self._png

    def current(self) -> dict[str, Any]:
        with self._lock:
            return _public_map(self._decoded) if self._decoded else {}

    def _ingest(self, object_name: str, payload: bytes) -> None:
        decoded = decode_upload(object_name, payload)
        if not decoded:
            return
        with self._lock:
            current = self._decoded
        if current and current.get("rooms") and not decoded.get("rooms"):
            decoded = dict(current)
            if "pixels" not in decoded:
                saved = self._saved_map()
                if saved:
                    decoded = saved
            robot = decode_upload(object_name, payload)
            if robot and robot.get("robot"):
                decoded["robot"] = robot["robot"]
        png = render_png(decoded) if decoded.get("pixels") is not None else self._png
        if png is None:
            return
        with self._lock:
            self._decoded = decoded
            self._png = png
            self._updated = time.time()
        (self.root / "latest.json").write_text(json.dumps(_public_map(decoded)))
        (self.root / "latest.png").write_bytes(png)

    def _load_existing(self) -> None:
        saved = self._saved_map()
        if saved:
            self._decoded = saved
            self._png = render_png(saved)
            self._updated = time.time()
            (self.root / "latest.json").write_text(json.dumps(_public_map(saved)))
            (self.root / "latest.png").write_bytes(self._png)
            return
        png_path = self.root / "latest.png"
        json_path = self.root / "latest.json"
        if png_path.exists() and json_path.exists():
            try:
                self._decoded = json.loads(json_path.read_text())
                self._png = png_path.read_bytes()
                self._updated = png_path.stat().st_mtime
            except Exception:
                self._decoded = None
                self._png = None

    def _saved_map(self) -> dict[str, Any] | None:
        candidates = sorted(self.root.rglob("9"), key=lambda path: path.stat().st_mtime, reverse=True)
        for path in candidates:
            if not path.is_file():
                continue
            decoded = decode_upload(str(path), path.read_bytes())
            if decoded and decoded.get("rooms"):
                return decoded
        return None

    def _safe_path(self, object_name: str) -> Path:
        cleaned = object_name.replace("\\", "/").lstrip("/")
        parts = [part for part in cleaned.split("/") if part not in {"", ".", ".."}]
        if not parts:
            raise ValueError("invalid object name")
        target = (self.root / Path(*parts)).resolve()
        if not str(target).startswith(str(self.root.resolve())):
            raise ValueError("invalid object name")
        return target


def decode_upload(object_name: str, payload: bytes) -> dict[str, Any] | None:
    text = payload.decode("utf-8", errors="ignore").strip()
    if text.startswith("{") or text.startswith("["):
        try:
            data = json.loads(text)
        except Exception:
            data = None
        if isinstance(data, dict):
            maps = data.get("mapstr") or data.get("maps") or []
            if isinstance(maps, list):
                selected = _select_saved_map(maps, data.get("curr_id"))
                if selected:
                    return selected
            if data.get("map"):
                return decode_frame(str(data["map"]))
        if isinstance(data, list):
            selected = _select_saved_map(data, None)
            if selected:
                return selected
    if text and not text.startswith("\x00"):
        decoded = decode_frame(text)
        if decoded:
            return decoded
    return decode_raw(payload)


def _select_saved_map(maps: list[Any], curr_id: Any) -> dict[str, Any] | None:
    decoded_maps: list[dict[str, Any]] = []
    for item in maps:
        if not isinstance(item, dict) or not item.get("map"):
            continue
        decoded = decode_frame(str(item["map"]))
        if not decoded:
            continue
        decoded["map_name"] = item.get("name") or decoded.get("map_name")
        decoded["map_index"] = item.get("id")
        decoded_maps.append(decoded)
    if not decoded_maps:
        return None
    current = None
    if curr_id is not None:
        for decoded in decoded_maps:
            if decoded.get("map_id") == curr_id or decoded.get("map_index") == curr_id:
                current = decoded
                break
    if current is None:
        current = next((item for item in decoded_maps if item.get("rooms")), decoded_maps[0])
    current["maps"] = [
        {
            "map_id": item.get("map_id"),
            "map_index": item.get("map_index"),
            "name": item.get("map_name"),
            "rooms": item.get("rooms") or [],
        }
        for item in decoded_maps
    ]
    return current


def decode_frame(raw_data: str) -> dict[str, Any] | None:
    raw_map = raw_data.replace("_", "/").replace("-", "+").strip()
    if "," in raw_map:
        raw_map = raw_map.split(",", 1)[0]
    if len(raw_map) < 8:
        return None
    pad = (-len(raw_map)) % 4
    try:
        compressed = base64.b64decode(raw_map + ("=" * pad))
        raw = zlib.decompress(compressed)
    except Exception:
        return None
    return decode_raw(raw)


def decode_raw(raw: bytes) -> dict[str, Any] | None:
    if len(raw) < HEADER_SIZE:
        return None
    map_id, frame_id = struct.unpack_from("<HH", raw, 0)
    frame_type = raw[4]
    robot_x, robot_y, robot_a = struct.unpack_from("<hhh", raw, 5)
    charger_x, charger_y, charger_a = struct.unpack_from("<hhh", raw, 11)
    grid_size, width, height = struct.unpack_from("<HHH", raw, 17)
    left, top = struct.unpack_from("<hh", raw, 23)
    if width <= 0 or height <= 0 or width > 2000 or height > 2000:
        return None
    image_size = HEADER_SIZE + width * height
    if len(raw) < image_size:
        return None
    pixels = raw[HEADER_SIZE:image_size]
    data_json: dict[str, Any] = {}
    if len(raw) > image_size:
        try:
            parsed = json.loads(raw[image_size:].decode("utf-8"))
            if isinstance(parsed, dict):
                data_json = parsed
        except Exception:
            data_json = {}
    rooms = _rooms_from_json(data_json, pixels, width, height, frame_type)
    vw = data_json.get("vw") if isinstance(data_json.get("vw"), dict) else {}
    return {
        "map_id": map_id,
        "frame_id": frame_id,
        "frame_type": frame_type,
        "width": width,
        "height": height,
        "grid_size": grid_size or 50,
        "left": left,
        "top": top,
        "robot": {"x": robot_x, "y": robot_y, "a": robot_a},
        "charger": {"x": charger_x, "y": charger_y, "a": charger_a},
        "rooms": rooms,
        "virtual_walls": _parse_lines(vw.get("line")),
        "no_go_zones": _parse_rects(vw.get("rect")),
        "no_mop_zones": _parse_rects(vw.get("mop")),
        "last_complete_clean_time": data_json.get("last_complete_clean_time"),
        "timestamp_ms": data_json.get("timestamp_ms"),
        "pixels": pixels,
    }


def render_png(decoded: dict[str, Any], scale: int = 3) -> bytes:
    width = int(decoded["width"])
    height = int(decoded["height"])
    pixels: bytes = decoded["pixels"]
    frame_type = int(decoded.get("frame_type") or 0)
    out_w = width * scale
    out_h = height * scale
    rows = []
    for y in range(height):
        src_y = height - 1 - y
        row = bytearray()
        for x in range(width):
            color = _pixel_color(pixels[src_y * width + x], frame_type)
            row.extend(color * scale)
        for _ in range(scale):
            rows.append(b"\x00" + bytes(row))
    _draw_overlays(rows, decoded, scale, out_w, out_h)
    _mark(rows, decoded.get("charger"), decoded, scale, out_w, out_h, (255, 215, 0))
    _mark(rows, decoded.get("robot"), decoded, scale, out_w, out_h, (220, 20, 60))
    raw = b"".join(rows)
    return _png_bytes(out_w, out_h, raw)


def _rooms_from_json(
    data_json: dict[str, Any],
    pixels: bytes,
    width: int,
    height: int,
    frame_type: int,
) -> list[dict[str, Any]]:
    found: dict[int, int] = {}
    for pixel in pixels:
        room_id = _room_id(pixel, frame_type)
        if room_id:
            found[room_id] = found.get(room_id, 0) + 1
    info = data_json.get("seg_inf") if isinstance(data_json.get("seg_inf"), dict) else {}
    rooms = []
    for room_id, area in sorted(found.items()):
        meta = info.get(str(room_id), {}) if isinstance(info, dict) else {}
        room_type = int(meta.get("type") or 0) if isinstance(meta, dict) else 0
        name = ROOM_TYPES.get(room_type, f"Room {room_id}")
        custom = meta.get("name") if isinstance(meta, dict) else None
        if custom:
            try:
                name = base64.b64decode(custom).decode("utf-8")
            except Exception:
                name = str(custom)
        rooms.append({"id": room_id, "name": name, "type": room_type, "area": area})
    return rooms


def _room_id(pixel: int, frame_type: int) -> int | None:
    if pixel <= 0:
        return None
    if frame_type == 73:  # 'I'
        segment_id = pixel & 0x1F
        if 0 < segment_id < 31:
            return segment_id
        return None
    segment_id = pixel & 0x3F
    if 0 < segment_id < 60:
        return segment_id
    return None


def _pixel_color(pixel: int, frame_type: int) -> tuple[int, int, int]:
    if pixel <= 0:
        return (18, 22, 28)
    room_id = _room_id(pixel, frame_type)
    wall = False
    if frame_type == 73:
        wall = ((pixel >> 5) & 0x03) > 0 or (pixel & 0x1F) == 31
    else:
        wall = (pixel & 0x3F) == 2 or bool(pixel >> 7)
    if wall:
        return (40, 44, 52)
    if room_id:
        return ROOM_COLORS[(room_id - 1) % len(ROOM_COLORS)]
    return (90, 98, 110)


def _mark(
    rows: list[bytes],
    point: dict[str, Any] | None,
    decoded: dict[str, Any],
    scale: int,
    out_w: int,
    out_h: int,
    color: tuple[int, int, int],
) -> None:
    if not point:
        return
    if abs(int(point.get("x") or 0)) >= 32000 or abs(int(point.get("y") or 0)) >= 32000:
        return
    grid = int(decoded.get("grid_size") or 50) or 50
    x = int((int(point["x"]) - int(decoded.get("left") or 0)) / grid)
    y = int((int(point["y"]) - int(decoded.get("top") or 0)) / grid)
    y = int(decoded["height"]) - 1 - y
    cx = x * scale + scale // 2
    cy = y * scale + scale // 2
    radius = max(2, scale)
    mutable = [bytearray(row) for row in rows]
    for dy in range(-radius, radius + 1):
        for dx in range(-radius, radius + 1):
            px = cx + dx
            py = cy + dy
            if 0 <= px < out_w and 0 <= py < out_h and dx * dx + dy * dy <= radius * radius:
                offset = 1 + px * 3
                mutable[py][offset : offset + 3] = bytes(color)
    rows[:] = [bytes(row) for row in mutable]


def _png_bytes(width: int, height: int, raw: bytes) -> bytes:
    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b"")


def _parse_lines(lines: Any) -> list[list[int]]:
    parsed: list[list[int]] = []
    if not isinstance(lines, list):
        return parsed
    for wall in lines:
        if isinstance(wall, (list, tuple)) and len(wall) >= 4:
            parsed.append([int(wall[0]), int(wall[1]), int(wall[2]), int(wall[3])])
    return parsed


def _parse_rects(areas: Any) -> list[list[int]]:
    parsed: list[list[int]] = []
    if not isinstance(areas, list):
        return parsed
    for area in areas:
        if isinstance(area, (list, tuple)) and len(area) >= 4:
            parsed.append([int(area[0]), int(area[1]), int(area[2]), int(area[3])])
    return parsed


def mm_to_png(decoded: dict[str, Any], x: int, y: int, scale: int) -> tuple[int, int]:
    grid = int(decoded.get("grid_size") or 50) or 50
    px = int((int(x) - int(decoded.get("left") or 0)) / grid)
    py = int((int(y) - int(decoded.get("top") or 0)) / grid)
    py = int(decoded["height"]) - 1 - py
    return px * scale + scale // 2, py * scale + scale // 2


def png_to_mm(decoded: dict[str, Any], canvas_x: float, canvas_y: float, scale: int) -> tuple[int, int]:
    grid = int(decoded.get("grid_size") or 50) or 50
    px = int(canvas_x / scale)
    py = int(decoded["height"]) - 1 - int(canvas_y / scale)
    mm_x = int(decoded.get("left") or 0) + px * grid
    mm_y = int(decoded.get("top") or 0) + py * grid
    return mm_x, mm_y


def _draw_overlays(
    rows: list[bytes],
    decoded: dict[str, Any],
    scale: int,
    out_w: int,
    out_h: int,
) -> None:
    mutable = [bytearray(row) for row in rows]
    for zone in decoded.get("no_go_zones") or []:
        _stroke_rect(mutable, decoded, zone, scale, out_w, out_h, (220, 60, 60))
    for zone in decoded.get("no_mop_zones") or []:
        _stroke_rect(mutable, decoded, zone, scale, out_w, out_h, (60, 140, 220))
    for wall in decoded.get("virtual_walls") or []:
        x1, y1 = mm_to_png(decoded, wall[0], wall[1], scale)
        x2, y2 = mm_to_png(decoded, wall[2], wall[3], scale)
        _stroke_line(mutable, x1, y1, x2, y2, out_w, out_h, (230, 70, 70))
    rows[:] = [bytes(row) for row in mutable]


def _stroke_rect(
    rows: list[bytearray],
    decoded: dict[str, Any],
    zone: list[int],
    scale: int,
    out_w: int,
    out_h: int,
    color: tuple[int, int, int],
) -> None:
    x1, y1 = mm_to_png(decoded, zone[0], zone[1], scale)
    x2, y2 = mm_to_png(decoded, zone[2], zone[3], scale)
    left, right = sorted((x1, x2))
    top, bottom = sorted((y1, y2))
    _stroke_line(rows, left, top, right, top, out_w, out_h, color)
    _stroke_line(rows, right, top, right, bottom, out_w, out_h, color)
    _stroke_line(rows, right, bottom, left, bottom, out_w, out_h, color)
    _stroke_line(rows, left, bottom, left, top, out_w, out_h, color)


def _stroke_line(
    rows: list[bytearray],
    x1: int,
    y1: int,
    x2: int,
    y2: int,
    out_w: int,
    out_h: int,
    color: tuple[int, int, int],
) -> None:
    steps = max(abs(x2 - x1), abs(y2 - y1), 1)
    pixel = bytes(color)
    for step in range(steps + 1):
        x = x1 + (x2 - x1) * step // steps
        y = y1 + (y2 - y1) * step // steps
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                px = x + dx
                py = y + dy
                if 0 <= px < out_w and 0 <= py < out_h:
                    offset = 1 + px * 3
                    rows[py][offset : offset + 3] = pixel


def _public_map(decoded: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in decoded.items() if key != "pixels"}
