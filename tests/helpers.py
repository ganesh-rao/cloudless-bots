"""Shared helpers for Cloudless Bots tests."""

from __future__ import annotations

import base64
import json
import socket
import struct
import sys
import zlib
from pathlib import Path
from typing import Any
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

CERT = ROOT / "certs" / "server_chain.pem"
KEY = ROOT / "certs" / "server.key"


def free_port() -> int:
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


def encode_map_frame(
    *,
    map_id: int = 12,
    frame_id: int = 1,
    frame_type: int = 73,
    width: int = 4,
    height: int = 3,
    pixels: bytes | None = None,
    extra: dict[str, Any] | None = None,
    robot: tuple[int, int, int] = (50, 50, 0),
    charger: tuple[int, int, int] = (0, 0, 0),
    grid_size: int = 50,
    left: int = 0,
    top: int = 0,
) -> str:
    header = bytearray(27)
    struct.pack_into("<HH", header, 0, map_id, frame_id)
    header[4] = frame_type
    struct.pack_into("<hhh", header, 5, *robot)
    struct.pack_into("<hhh", header, 11, *charger)
    struct.pack_into("<HHH", header, 17, grid_size, width, height)
    struct.pack_into("<hh", header, 23, left, top)
    if pixels is None:
        pixels = bytes([1, 1, 2, 0, 1, 31, 2, 0, 0, 2, 2, 0])
    payload = extra if extra is not None else {
        "seg_inf": {"1": {"type": 4}},
        "vw": {"line": [[0, 0, 50, 0]], "rect": [[0, 0, 50, 50]], "mop": [[0, 0, 10, 10]]},
    }
    raw = bytes(header) + pixels + json.dumps(payload).encode()
    return base64.b64encode(zlib.compress(raw)).decode()


def auto_reply_protocol(store, maps=None, advertise_host: str = "127.0.0.1"):
    from cloudless_bots.protocol import DreameProtocol

    published: list[tuple[str, bytes, int]] = []

    def publish(topic: str, payload: bytes, qos: int) -> None:
        published.append((topic, payload, qos))
        message = json.loads(payload.decode())
        method = message.get("method")
        if method == "get_properties":
            result = [
                {"siid": item["siid"], "piid": item["piid"], "value": 1, "code": 0}
                for item in message.get("params") or []
            ]
        elif method == "set_properties":
            result = [{"code": 0} for _ in message.get("params") or []]
        else:
            result = {"code": 0, "out": [{"value": 0}]}
        reply = {"id": message["id"], "did": message.get("did"), "data": {"id": message["id"], "result": result}}
        protocol.handle_publish(f"/recv/{message['did']}/", json.dumps(reply).encode())

    protocol = DreameProtocol(store, publish, maps=maps, advertise_host=advertise_host)
    protocol.published = published  # type: ignore[attr-defined]
    return protocol


def patch_map_sleep():
    return patch("cloudless_bots.protocol.time.sleep")


def close_http_error(raised) -> int:
    try:
        return raised.exception.code
    finally:
        raised.exception.close()
