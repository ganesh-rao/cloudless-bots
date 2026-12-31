"""Tiny DNS server that steers Dreame hostnames to this machine."""

from __future__ import annotations

import logging
import socket
import struct
import threading

log = logging.getLogger("cloudless_bots.dns")

DREAME_SUFFIXES = (
    ".iot.dreame.tech",
    ".dreame.tech",
    ".iot.dreame.life",
)


class DnsServer:
    def __init__(
        self,
        bind: str,
        port: int,
        advertise_ip: str,
        upstream: str,
        capture=None,
        steer_local=None,
    ) -> None:
        self.bind = bind
        self.port = port
        self.advertise_ip = advertise_ip
        self.upstream = upstream
        self.capture = capture
        self.steer_local = steer_local
        self._sock: socket.socket | None = None
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()

    def start(self) -> None:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((self.bind, self.port))
        sock.settimeout(1.0)
        self._sock = sock
        self._thread = threading.Thread(target=self._serve, name="dns-server", daemon=True)
        self._thread.start()
        log.info("DNS listening on %s:%s -> %s", self.bind, self.port, self.advertise_ip)

    def stop(self) -> None:
        self._stop.set()
        if self._sock:
            try:
                self._sock.close()
            except OSError:
                pass

    def _serve(self) -> None:
        assert self._sock is not None
        while not self._stop.is_set():
            try:
                data, addr = self._sock.recvfrom(2048)
            except socket.timeout:
                continue
            except OSError:
                break
            reply = None
            try:
                reply = self._handle(data)
            except Exception as exc:
                log.debug("DNS query failed: %s", exc)
            if reply:
                self._sock.sendto(reply, addr)
            if self.capture:
                self.capture.note_dns(data, addr, reply)

    def _handle(self, data: bytes) -> bytes | None:
        if len(data) < 12:
            return None
        name, qtype, offset = _parse_question(data)
        if name and qtype == 1 and _is_dreame_name(name):
            if self.steer_local is None or self.steer_local():
                return _a_response(data, offset, self.advertise_ip)
        return _forward(data, self.upstream)


def _is_dreame_name(name: str) -> bool:
    lowered = name.rstrip(".").lower()
    return any(lowered == suffix[1:] or lowered.endswith(suffix) for suffix in DREAME_SUFFIXES)


def _parse_question(data: bytes) -> tuple[str, int, int]:
    offset = 12
    labels = []
    while offset < len(data):
        length = data[offset]
        offset += 1
        if length == 0:
            break
        labels.append(data[offset : offset + length].decode("ascii", "ignore"))
        offset += length
    qtype = int.from_bytes(data[offset : offset + 2], "big") if offset + 4 <= len(data) else 0
    return ".".join(labels), qtype, offset + 4


def _a_response(query: bytes, question_end: int, ip: str) -> bytes:
    header = bytearray(query[:12])
    header[2] = 0x81
    header[3] = 0x80
    header[6:8] = b"\x00\x01"
    answer = b"\xc0\x0c" + struct.pack("!HHIH", 1, 1, 30, 4) + socket.inet_aton(ip)
    return bytes(header) + query[12:question_end] + answer


def _forward(query: bytes, upstream: str) -> bytes | None:
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.settimeout(2.0)
    try:
        sock.sendto(query, (upstream, 53))
        data, _ = sock.recvfrom(2048)
        return data
    except OSError:
        return None
    finally:
        sock.close()
