"""Plain-HTTP upload server for robot map and log files."""

from __future__ import annotations

import logging
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import unquote, urlparse

from .maps import MapStore

log = logging.getLogger("cloudless_bots.uploads")

PREFIXES = (
    "/iot/tmp/000000/",
    "/device-log/pack/000000/",
    "/upload/",
)


class UploadServer:
    def __init__(self, host: str, port: int, maps: MapStore, capture=None) -> None:
        self.host = host
        self.port = port
        self.maps = maps
        self.capture = capture
        self._httpd: ThreadingHTTPServer | None = None

    def start(self) -> None:
        maps = self.maps
        capture = self.capture

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, fmt: str, *args) -> None:
                log.debug(fmt, *args)

            def do_GET(self) -> None:  # noqa: N802
                self._ok()

            def do_HEAD(self) -> None:  # noqa: N802
                self._ok()

            def do_OPTIONS(self) -> None:  # noqa: N802
                self._ok()

            def do_PUT(self) -> None:  # noqa: N802
                self._store()

            def do_POST(self) -> None:  # noqa: N802
                self._store()

            def _store(self) -> None:
                path = unquote(urlparse(self.path).path)
                object_name = _object_name(path)
                if not object_name:
                    self._ok(404, b"not found")
                    return
                length = int(self.headers.get("Content-Length") or 0)
                if length < 0 or length > 64 * 1024 * 1024:
                    self._ok(413, b"too large")
                    return
                payload = self.rfile.read(length) if length else b""
                if capture:
                    capture.note_upload(object_name, payload)
                try:
                    maps.save_upload(object_name, payload)
                except Exception as exc:
                    log.warning("upload failed: %s", exc)
                    self._ok(400, b"bad upload")
                    return
                log.info("stored upload %s (%s bytes)", object_name, len(payload))
                self._ok()

            def _ok(self, code: int = 200, body: bytes = b"ok") -> None:
                self.send_response(code)
                self.send_header("Content-Type", "text/plain")
                self.send_header("Allow", "PUT, POST, GET, HEAD, OPTIONS")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(body)

        self._httpd = ThreadingHTTPServer((self.host, self.port), Handler)
        import threading

        thread = threading.Thread(target=self._httpd.serve_forever, name="upload-server", daemon=True)
        thread.start()
        log.info("Upload server listening on %s:%s", self.host, self.port)

    def stop(self) -> None:
        if self._httpd:
            self._httpd.shutdown()
            self._httpd.server_close()
            self._httpd = None


def _object_name(path: str) -> str | None:
    for prefix in PREFIXES:
        if path.startswith(prefix):
            name = path[len(prefix) :]
            return name or None
    if path.startswith("/iot/"):
        return path.lstrip("/")
    return None
