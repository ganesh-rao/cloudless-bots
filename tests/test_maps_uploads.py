"""Map decode, store, render, and upload server tests."""

from __future__ import annotations

import base64
import json
import os
import socket
import struct
import tempfile
import unittest
import zlib
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from tests.helpers import close_http_error, encode_map_frame, free_port

from cloudless_bots.maps import (
    MapStore,
    decode_frame,
    decode_raw,
    decode_upload,
    mm_to_png,
    png_to_mm,
    render_png,
)
from cloudless_bots.uploads import UploadServer, _object_name


class MapDecodeTests(unittest.TestCase):
    def test_decode_variants_and_failures(self) -> None:
        encoded = encode_map_frame()
        self.assertIsNone(decode_frame("short"))
        self.assertIsNone(decode_frame("!!!!!!!!"))
        self.assertIsNone(decode_raw(b"tiny"))
        bad_size = bytearray(27)
        struct.pack_into("<HHH", bad_size, 17, 50, 0, 3)
        self.assertIsNone(decode_raw(bytes(bad_size)))
        huge = bytearray(27)
        struct.pack_into("<HHH", huge, 17, 50, 2001, 3)
        self.assertIsNone(decode_raw(bytes(huge)))
        truncated = bytearray(27)
        struct.pack_into("<HHH", truncated, 17, 50, 4, 3)
        self.assertIsNone(decode_raw(bytes(truncated)))

        header = bytearray(27)
        struct.pack_into("<HH", header, 0, 3, 1)
        header[4] = 1
        struct.pack_into("<hhh", header, 5, 0, 0, 0)
        struct.pack_into("<hhh", header, 11, 0, 0, 0)
        struct.pack_into("<HHH", header, 17, 0, 2, 2)
        pixels = bytes([0, 2, 61, 0x80])
        raw = bytes(header) + pixels + b"not-json"
        decoded = decode_raw(raw)
        self.assertEqual(decoded["grid_size"], 50)
        self.assertEqual(decoded["rooms"][0]["id"], 2)

        named = encode_map_frame(
            extra={"seg_inf": {"1": {"type": 0, "name": base64.b64encode(b"Office").decode()}}}
        )
        self.assertEqual(decode_frame(named)["rooms"][0]["name"], "Office")
        broken_name = encode_map_frame(
            extra={"seg_inf": {"1": {"type": 0, "name": base64.b64encode(b"\xff").decode()}}}
        )
        self.assertEqual(decode_frame(broken_name)["rooms"][0]["name"], base64.b64encode(b"\xff").decode())
        no_meta = encode_map_frame(extra={"seg_inf": "bad"})
        self.assertTrue(decode_frame(no_meta)["rooms"])

        comma = encoded.replace("/", "_").replace("+", "-") + ",meta"
        self.assertIsNotNone(decode_frame(comma))

        wrapped = {"map": encoded}
        self.assertEqual(decode_upload("x", json.dumps(wrapped).encode())["map_id"], 12)
        listed = decode_upload("x", json.dumps([{"id": 0, "name": "A", "map": encoded}]).encode())
        self.assertEqual(listed["map_name"], "A")
        self.assertIsNone(decode_upload("x", b"{bad"))
        self.assertIsNone(decode_upload("x", b"\x00\x01"))
        self.assertIsNotNone(decode_upload("x", encoded.encode()))
        current = decode_upload(
            "x",
            json.dumps(
                {
                    "curr_id": 12,
                    "mapstr": [
                        "skip",
                        {"id": 1},
                        {"id": 2, "map": "!!!!"},
                        {"id": 0, "name": "Now", "map": encoded},
                    ],
                }
            ).encode(),
        )
        self.assertEqual(current["map_name"], "Now")
        fallback = decode_upload(
            "x",
            json.dumps({"maps": [{"id": 9, "map": encode_map_frame(pixels=bytes(12), extra={})}]}).encode(),
        )
        self.assertIsNotNone(fallback)

    def test_render_overlays_and_coordinates(self) -> None:
        decoded = decode_frame(encode_map_frame())
        png = render_png(decoded, scale=1)
        self.assertTrue(png.startswith(b"\x89PNG"))
        decoded["robot"] = None
        decoded["charger"] = {"x": 40000, "y": 0}
        render_png(decoded, scale=1)
        other = decode_frame(
            encode_map_frame(frame_type=1, pixels=bytes([0, 2, 1, 0x81, 61, 0, 1, 2, 0, 0, 1, 0]), extra={})
        )
        render_png(other, scale=1)
        self.assertEqual(mm_to_png(decoded, 0, 0, 1)[0], 0)
        self.assertEqual(png_to_mm(decoded, 0, 0, 1), (0, 100))


class MapStoreTests(unittest.TestCase):
    def test_snapshot_reload_and_invalid_names(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            store = MapStore(root)
            self.assertFalse(store.snapshot()["available"])
            self.assertIsNone(store.png())
            self.assertEqual(store.current(), {})
            with self.assertRaises(ValueError):
                store.save_upload("..", b"x")
            with self.assertRaises(ValueError):
                store.save_upload("", b"x")

            encoded = encode_map_frame()
            store.save_upload("ali_dreame/local/1/9", json.dumps({"mapstr": [{"id": 0, "map": encoded}]}).encode())
            self.assertTrue(store.snapshot()["available"])
            self.assertIsNotNone(store.png())
            self.assertEqual(store.current()["map_id"], 12)

            reloaded = MapStore(root)
            self.assertTrue(reloaded.snapshot()["available"])

            empty_rooms = encode_map_frame(pixels=bytes(12), extra={}, robot=(10, 10, 0))
            store.save_upload("ali_dreame/local/1/0", empty_rooms.encode())
            self.assertTrue(store.current()["rooms"])
            self.assertEqual(store.current()["robot"]["x"], 10)

            outside = Path(tmp).parent / "outside-map"
            outside.write_bytes(b"nope")
            link = root / "escape"
            try:
                link.symlink_to(outside)
                with self.assertRaises(ValueError):
                    store._safe_path("escape")
            finally:
                if link.exists() or link.is_symlink():
                    link.unlink()
                outside.unlink(missing_ok=True)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "latest.json").write_text("{bad")
            (root / "latest.png").write_bytes(b"png")
            store = MapStore(root)
            self.assertIsNone(store.png())

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            public = {"width": 1, "height": 1, "rooms": [{"id": 1, "name": "Kitchen"}], "grid_size": 50}
            (root / "latest.json").write_text(json.dumps(public))
            (root / "latest.png").write_bytes(b"\x89PNG")
            store = MapStore(root)
            empty_rooms = encode_map_frame(pixels=bytes(12), extra={}, robot=(5, 6, 0))
            store.save_upload("robot", empty_rooms.encode())
            self.assertEqual(store.png(), b"\x89PNG")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            store = MapStore(root)
            store._decoded = {"width": 1, "height": 1, "rooms": [{"id": 1}], "robot": {"x": 0, "y": 0}}
            store._png = None
            empty_rooms = encode_map_frame(pixels=bytes(12), extra={})
            store.save_upload("robot", empty_rooms.encode())
            self.assertIsNone(store.png())

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "9").mkdir()
            (root / "notes").write_text("x")
            store = MapStore(root)
            self.assertFalse(store.snapshot()["available"])


class UploadServerTests(unittest.TestCase):
    def test_methods_and_error_paths(self) -> None:
        self.assertIsNone(_object_name("/other"))
        self.assertIsNone(_object_name("/iot/tmp/000000/"))
        self.assertEqual(_object_name("/iot/maps/1"), "iot/maps/1")
        self.assertEqual(_object_name("/upload/camera/a.bin"), "camera/a.bin")

        with tempfile.TemporaryDirectory() as tmp:
            maps = MapStore(Path(tmp))
            port = free_port()
            server = UploadServer("127.0.0.1", port, maps)
            server.start()
            try:
                for method in ("GET", "HEAD", "OPTIONS"):
                    req = Request(f"http://127.0.0.1:{port}/health", method=method)
                    with urlopen(req, timeout=3) as response:
                        body = response.read()
                        if method != "HEAD":
                            self.assertEqual(body, b"ok")

                req = Request(f"http://127.0.0.1:{port}/nope", data=b"x", method="PUT")
                with self.assertRaises(HTTPError) as raised:
                    urlopen(req, timeout=3)
                self.assertEqual(close_http_error(raised), 404)

                req = Request(
                    f"http://127.0.0.1:{port}/upload/camera/photo.bin",
                    data=b"abc",
                    method="POST",
                )
                with urlopen(req, timeout=3) as response:
                    self.assertEqual(response.read(), b"ok")

                with self.assertRaises(HTTPError) as raised:
                    _raw_http(port, b"PUT /upload/big HTTP/1.1\r\nHost: x\r\nContent-Length: 67108865\r\n\r\n")
                self.assertEqual(close_http_error(raised), 413)

                with self.assertRaises(HTTPError) as raised:
                    _raw_http(port, b"PUT /upload/neg HTTP/1.1\r\nHost: x\r\nContent-Length: -1\r\n\r\n")
                self.assertEqual(close_http_error(raised), 413)

                with patch.object(maps, "save_upload", side_effect=RuntimeError("disk")):
                    req = Request(f"http://127.0.0.1:{port}/upload/fail.bin", data=b"abc", method="PUT")
                    with self.assertRaises(HTTPError) as raised:
                        urlopen(req, timeout=3)
                    self.assertEqual(close_http_error(raised), 400)

                req = Request(f"http://127.0.0.1:{port}/upload/empty.bin", data=b"", method="PUT")
                with urlopen(req, timeout=3) as response:
                    self.assertEqual(response.read(), b"ok")
            finally:
                server.stop()
            server.stop()


def _raw_http(port: int, payload: bytes) -> None:
    sock = socket.create_connection(("127.0.0.1", port), timeout=3)
    try:
        sock.sendall(payload)
        data = sock.recv(1024)
    finally:
        sock.close()
    status = int(data.split()[1])
    if status >= 400:
        raise HTTPError(f"http://127.0.0.1:{port}", status, "error", hdrs=None, fp=None)


if __name__ == "__main__":
    unittest.main()
