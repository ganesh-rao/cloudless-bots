"""Forward untested Dreame robot traffic to the real cloud and record it."""

from __future__ import annotations

import logging
import select
import socket
import ssl
import threading
from typing import Any, Callable

from .models import describe_model, model_from_firmware
from .state import StateStore

log = logging.getLogger("cloudless_bots.proxy")

DEFAULT_DREAME_HOST = "10000.mt.eu.iot.dreame.tech"
EXTRA_PROXY_PORTS = (8883, 443, 80)


def identity_model(store: StateStore) -> str | None:
    if store.state.model:
        return store.state.model
    return model_from_firmware(store.state.properties.get("99.17"))


def local_control(store: StateStore) -> bool:
    model = identity_model(store)
    return bool(model) and bool(describe_model(model).get("supported"))


def parse_tls_sni(data: bytes) -> str | None:
    if len(data) < 5 or data[0] != 0x16:
        return None
    try:
        offset = 5
        if data[offset] != 0x01:
            return None
        offset += 4
        offset += 2 + 32
        session_len = data[offset]
        offset += 1 + session_len
        cipher_len = int.from_bytes(data[offset : offset + 2], "big")
        offset += 2 + cipher_len
        compress_len = data[offset]
        offset += 1 + compress_len
        if offset + 2 > len(data):
            return None
        ext_len = int.from_bytes(data[offset : offset + 2], "big")
        offset += 2
        end = min(len(data), offset + ext_len)
        while offset + 4 <= end:
            ext_type = int.from_bytes(data[offset : offset + 2], "big")
            ext_size = int.from_bytes(data[offset + 2 : offset + 4], "big")
            offset += 4
            if ext_type == 0 and offset + 5 <= end:
                name_len = int.from_bytes(data[offset + 3 : offset + 5], "big")
                name = data[offset + 5 : offset + 5 + name_len]
                return name.decode("ascii", "ignore") or None
            offset += ext_size
    except (IndexError, ValueError):
        return None
    return None


def parse_http_host(data: bytes) -> str | None:
    text = data.decode("latin-1")
    for line in text.split("\r\n"):
        if line.lower().startswith("host:"):
            host = line.split(":", 1)[1].strip()
            return host.split(":")[0] or None
    return None


def resolve_upstream(host: str, dns_server: str) -> str | None:
    return _query_a(host, dns_server)


def _query_a(name: str, server: str, port: int = 53, timeout: float = 2.0) -> str | None:
    query = _dns_query(name)
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.settimeout(timeout)
    try:
        sock.sendto(query, (server, port))
        data, _ = sock.recvfrom(2048)
    except OSError:
        return None
    finally:
        sock.close()
    return _dns_a_answer(data)


def _dns_query(name: str) -> bytes:
    header = b"\x12\x34\x01\x00\x00\x01\x00\x00\x00\x00\x00\x00"
    question = b"".join(bytes([len(part)]) + part.encode("ascii") for part in name.split(".")) + b"\x00"
    return header + question + b"\x00\x01\x00\x01"


def _dns_a_answer(data: bytes) -> str | None:
    if len(data) < 12:
        return None
    answers = int.from_bytes(data[6:8], "big")
    offset = 12
    try:
        offset = _skip_name(data, offset) + 4
        for _ in range(answers):
            offset = _skip_name(data, offset)
            if offset + 10 > len(data):
                return None
            rtype = int.from_bytes(data[offset : offset + 2], "big")
            rdlength = int.from_bytes(data[offset + 8 : offset + 10], "big")
            offset += 10
            rdata = data[offset : offset + rdlength]
            offset += rdlength
            if rtype == 1 and rdlength == 4:
                return socket.inet_ntoa(rdata)
    except (IndexError, OSError):
        return None
    return None


def _skip_name(data: bytes, offset: int) -> int:
    while offset < len(data):
        length = data[offset]
        if length == 0:
            return offset + 1
        if length & 0xC0 == 0xC0:
            return offset + 2
        offset += 1 + length
    raise IndexError("truncated DNS name")


class CloudProxy:
    def __init__(
        self,
        bind: str,
        ports: set[int],
        upstream_dns: str,
        proxy_host: str | None = None,
        proxy_port: int | None = None,
        capture=None,
    ) -> None:
        self.bind = bind
        self.ports = set(ports)
        self.upstream_dns = upstream_dns
        self.proxy_host = proxy_host
        self.proxy_port = proxy_port
        self.capture = capture
        self._socks: list[socket.socket] = []
        self._threads: list[threading.Thread] = []
        self._stop = threading.Event()
        self._sock: socket.socket | None = None
        self.running = False

    def start(self) -> None:
        self._stop.clear()
        for port in sorted(self.ports):
            sock = None
            try:
                sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                sock.bind((self.bind, port))
                sock.listen(20)
                sock.settimeout(1.0)
            except OSError as exc:
                log.warning("proxy port %s unavailable: %s", port, exc)
                if sock:
                    try:
                        sock.close()
                    except OSError:
                        pass
                continue
            self._socks.append(sock)
            self._sock = sock
            thread = threading.Thread(target=self._serve, args=(sock, port), daemon=True)
            thread.start()
            self._threads.append(thread)
        self.running = bool(self._socks)

    def stop(self) -> None:
        self._stop.set()
        self.running = False
        for sock in self._socks:
            try:
                sock.close()
            except OSError:
                pass
        self._socks = []
        if self._sock:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None
        for thread in self._threads:
            thread.join(timeout=2)
        self._threads = []

    def _serve(self, sock: socket.socket, port: int) -> None:
        while not self._stop.is_set():
            try:
                raw, addr = sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            threading.Thread(target=self._handle, args=(raw, addr, port), daemon=True).start()

    def _handle(self, raw: socket.socket, addr, port: int = 0) -> None:
        try:
            first = raw.recv(4096, socket.MSG_PEEK)
        except OSError:
            _close(raw)
            return
        if not first:
            _close(raw)
            return
        host = parse_tls_sni(first) or parse_http_host(first) or DEFAULT_DREAME_HOST
        target_host = self.proxy_host
        target_port = self.proxy_port or port
        if not target_host:
            target_host = resolve_upstream(host, self.upstream_dns)
        if not target_host:
            _close(raw)
            return
        try:
            upstream = socket.create_connection((target_host, int(target_port)), timeout=5)
        except OSError:
            _close(raw)
            return
        peer = f"{addr[0]}:{addr[1]}"
        _pump(raw, upstream, self.capture, "proxy", peer)


def pump_mqtt(
    robot: Any,
    upstream: Any,
    store: StateStore,
    capture=None,
    tls: bool = True,
    peer: str = "",
) -> str:
    robot_open = True
    upstream_open = True
    sockets = [robot, upstream]
    while robot_open and upstream_open:
        readable, _, _ = select.select(sockets, [], [], 1.0)
        if robot in readable:
            packet = _read_mqtt(robot)
            if packet is None:
                robot_open = False
            else:
                _note_mqtt(capture, "in", packet, tls, peer)
                _note_connect(store, packet)
                _learn_identity(store, packet)
                try:
                    upstream.sendall(packet)
                except OSError:
                    upstream_open = False
                if local_control(store):
                    _close(upstream)
                    return "local"
        if upstream_open and upstream in readable:
            packet = _read_mqtt(upstream)
            if packet is None:
                upstream_open = False
            else:
                _note_mqtt(capture, "out", packet, tls, peer)
                try:
                    robot.sendall(packet)
                except OSError:
                    robot_open = False
    if robot_open:
        store.mark_offline()
    _close(robot)
    _close(upstream)
    return "done"


def open_upstream(
    host: str,
    port: int,
    tls: bool,
    server_hostname: str,
) -> Any:
    raw = socket.create_connection((host, port), timeout=5)
    if not tls:
        return raw
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    return ctx.wrap_socket(raw, server_hostname=server_hostname)


def _read_mqtt(sock: Any) -> bytes | None:
    from . import mqtt

    packet = mqtt.read_packet(sock, timeout=30)
    if not packet:
        return None
    packet_type, flags, payload = packet
    return mqtt.packet(packet_type, flags, payload)


def _note_mqtt(capture, direction: str, packet: bytes, tls: bool, peer: str) -> None:
    if not capture or not packet:
        return
    capture.note_raw("mqtt-proxy", direction, packet, peer)
    from . import mqtt

    try:
        parsed = mqtt.read_packet(_BytesSock(packet))
    except Exception:
        return
    if not parsed or parsed[0] != mqtt.PUBLISH:
        return
    pub = mqtt.parse_publish(parsed[1], parsed[2])
    capture.note_mqtt(direction, pub.topic, pub.payload, tls)


class _BytesSock:
    def __init__(self, data: bytes) -> None:
        self._data = data
        self._offset = 0

    def settimeout(self, _timeout: float) -> None:
        return None

    def recv(self, size: int) -> bytes:
        chunk = self._data[self._offset : self._offset + size]
        self._offset += len(chunk)
        return chunk


def _note_connect(store: StateStore, packet: bytes) -> None:
    from . import mqtt

    try:
        parsed = mqtt.read_packet(_BytesSock(packet))
    except Exception:
        return
    if not parsed or parsed[0] != mqtt.CONNECT:
        return
    try:
        connect = mqtt.parse_connect(parsed[2])
    except Exception:
        return
    did = None
    if connect.client_id.startswith("device_"):
        did = connect.client_id.split("_", 1)[1]
    store.mark_online(connect.client_id, did)


def _learn_identity(store: StateStore, packet: bytes) -> None:
    from . import mqtt

    try:
        parsed = mqtt.read_packet(_BytesSock(packet))
    except Exception:
        return
    if not parsed or parsed[0] != mqtt.PUBLISH:
        return
    pub = mqtt.parse_publish(parsed[1], parsed[2])
    try:
        import json

        message = json.loads(pub.payload.decode("utf-8"))
    except Exception:
        return
    if not isinstance(message, dict):
        return
    data = message.get("data") if isinstance(message.get("data"), dict) else {}
    method = data.get("method") or message.get("method")
    params = data.get("params") if isinstance(data.get("params"), dict) else {}
    inner = params.get("params") if isinstance(params.get("params"), dict) else params
    model = inner.get("model") or params.get("model")
    firmware = inner.get("fw_ver") or inner.get("ver") or params.get("fw_ver")
    if method == "properties_changed" and isinstance(data.get("params"), list):
        store.update_properties(data.get("params"))
    if method in {"_otc.info", "dev_start"} or model:
        store.set_identity(model=model, firmware=firmware)


def _pump(left: socket.socket, right: socket.socket, capture, channel: str, peer: str) -> None:
    sockets = [left, right]
    try:
        while True:
            readable, _, _ = select.select(sockets, [], [], 1.0)
            if not readable:
                continue
            for sock in readable:
                other = right if sock is left else left
                try:
                    data = sock.recv(16384)
                except OSError:
                    return
                if not data:
                    return
                if capture:
                    direction = "in" if sock is left else "out"
                    capture.note_raw(channel, direction, data, peer)
                try:
                    other.sendall(data)
                except OSError:
                    return
    finally:
        _close(left)
        _close(right)


def _close(sock: Any) -> None:
    try:
        sock.close()
    except Exception:
        pass
