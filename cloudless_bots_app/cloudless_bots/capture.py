"""Full robot traffic capture for untested Dreame models."""

from __future__ import annotations

import base64
import io
import json
import socket
import ssl
import struct
import threading
import time
import zipfile
from pathlib import Path
from typing import Any, Callable

DISCLAIMER = (
    "This capture keeps the robot's full network data, including maps, "
    "device details, and login fields. Nothing is stripped yet."
)

PCAP_MAGIC = b"\xd4\xc3\xb2\xa1"
LINKTYPE_ETHERNET = 1


def write_pcap(frames: list[bytes]) -> bytes:
    out = io.BytesIO()
    out.write(PCAP_MAGIC)
    out.write(struct.pack("<HHIIII", 2, 4, 0, 0, 65535, LINKTYPE_ETHERNET))
    now = time.time()
    for index, frame in enumerate(frames):
        stamp = now + (index * 0.000001)
        seconds = int(stamp)
        micros = int((stamp - seconds) * 1_000_000)
        out.write(struct.pack("<IIII", seconds, micros, len(frame), len(frame)))
        out.write(frame)
    return out.getvalue()


def _payload_fields(data: bytes) -> dict[str, str]:
    return {
        "b64": base64.b64encode(data).decode("ascii"),
        "text": data.decode("latin-1"),
    }


class CaptureStore:
    def __init__(self, root: Path) -> None:
        self.root = root
        self._lock = threading.Lock()
        self._mqtt: list[dict[str, Any]] = []
        self._raw: list[dict[str, Any]] = []
        self._dns: list[dict[str, Any]] = []
        self._uploads: dict[str, bytes] = {}
        self._packets: list[bytes] = []
        self._status: dict[str, Any] = {}
        self._keeping = False
        self._model = ""
        self._sniffer: PacketSniffer | None = None
        self.pcap_error = ""

    def start(self, ports: set[int] | None = None) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        if ports:
            self._sniffer = PacketSniffer(self.note_packet, ports)
            self._sniffer.start()
            self.pcap_error = self._sniffer.error or ""

    def stop(self) -> None:
        if self._sniffer:
            self._sniffer.stop()
            self._sniffer = None

    def note_mqtt(self, direction: str, topic: str, payload: bytes, tls: bool) -> None:
        item = {
            "time": time.time(),
            "direction": direction,
            "topic": topic,
            "tls": tls,
            **_payload_fields(payload),
        }
        with self._lock:
            self._mqtt.append(item)

    def note_raw(self, channel: str, direction: str, data: bytes, peer: str = "") -> None:
        if not data:
            return
        item = {
            "time": time.time(),
            "channel": channel,
            "direction": direction,
            "peer": peer,
            **_payload_fields(data),
        }
        with self._lock:
            self._raw.append(item)

    def note_dns(self, query: bytes, addr: tuple[str, int], reply: bytes | None) -> None:
        item = {
            "time": time.time(),
            "peer": f"{addr[0]}:{addr[1]}",
            "query": _payload_fields(query),
            "reply": _payload_fields(reply or b""),
        }
        with self._lock:
            self._dns.append(item)

    def note_upload(self, object_name: str, payload: bytes) -> None:
        with self._lock:
            self._uploads[object_name] = payload

    def note_packet(self, frame: bytes) -> None:
        if not frame:
            return
        with self._lock:
            self._packets.append(frame)

    def sync(self, store: Any) -> None:
        snapshot = store.full_snapshot()
        known = bool(getattr(store.state, "model", None))
        with self._lock:
            self._status = snapshot
            self._model = str(snapshot.get("model") or "")
            if known and snapshot.get("supported") is False:
                self._keeping = True
            elif known and snapshot.get("supported") is True:
                self._keeping = False
                self._mqtt.clear()
                self._raw.clear()
                self._dns.clear()
                self._uploads.clear()
                self._packets.clear()

    def status(self) -> dict[str, Any]:
        with self._lock:
            return {
                "keeping": self._keeping,
                "model": self._model,
                "disclaimer": DISCLAIMER,
                "pcap": bool(self._packets) or (self._sniffer.running if self._sniffer else False),
                "pcap_error": self.pcap_error,
            }

    def zip_bytes(self) -> bytes | None:
        with self._lock:
            if not self._keeping:
                return None
            mqtt_lines = "".join(json.dumps(item, separators=(",", ":")) + "\n" for item in self._mqtt)
            raw_lines = "".join(json.dumps(item, separators=(",", ":")) + "\n" for item in self._raw)
            dns_lines = "".join(json.dumps(item, separators=(",", ":")) + "\n" for item in self._dns)
            uploads = dict(self._uploads)
            packets = list(self._packets)
            status = dict(self._status)
            model = self._model
        manifest = {
            "model": model,
            "disclaimer": DISCLAIMER,
            "stripped": False,
        }
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("manifest.json", json.dumps(manifest, indent=2) + "\n")
            archive.writestr("status.json", json.dumps(status, indent=2) + "\n")
            archive.writestr("mqtt.jsonl", mqtt_lines)
            archive.writestr("raw.jsonl", raw_lines)
            archive.writestr("dns.jsonl", dns_lines)
            archive.writestr("traffic.pcap", write_pcap(packets))
            for name, payload in uploads.items():
                archive.writestr(f"uploads/{name}", payload)
        return buffer.getvalue()


class PacketSniffer:
    def __init__(self, on_packet: Callable[[bytes], None], ports: set[int]) -> None:
        self.on_packet = on_packet
        self.ports = ports
        self.running = False
        self.error = ""
        self._sock: socket.socket | None = None
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()

    def start(self) -> None:
        try:
            sock = socket.socket(socket.AF_PACKET, socket.SOCK_RAW, socket.ntohs(3))
            sock.settimeout(1.0)
        except OSError as exc:
            self.running = False
            self.error = str(exc)
            return
        self._sock = sock
        self._stop.clear()
        self.running = True
        self._thread = threading.Thread(target=self._serve, name="packet-sniffer", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self.running = False
        if self._sock:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None
        if self._thread:
            self._thread.join(timeout=2)
            self._thread = None

    def _serve(self) -> None:
        sock = self._sock
        if sock is None:
            return
        while not self._stop.is_set():
            try:
                frame = sock.recv(65535)
            except socket.timeout:
                continue
            except OSError:
                break
            if frame_matches(frame, self.ports):
                self.on_packet(frame)
        self.running = False


def frame_matches(frame: bytes, ports: set[int]) -> bool:
    if len(frame) < 34:
        return False
    ethertype = int.from_bytes(frame[12:14], "big")
    offset = 14
    if ethertype == 0x8100 and len(frame) >= 38:
        ethertype = int.from_bytes(frame[16:18], "big")
        offset = 18
    if ethertype != 0x0800:
        return False
    ihl = (frame[offset] & 0x0F) * 4
    if ihl < 20 or len(frame) < offset + ihl + 4:
        return False
    protocol = frame[offset + 9]
    if protocol not in {6, 17}:
        return False
    ports_at = offset + ihl
    src = int.from_bytes(frame[ports_at : ports_at + 2], "big")
    dst = int.from_bytes(frame[ports_at + 2 : ports_at + 4], "big")
    return src in ports or dst in ports


class CaptureSocket:
    def __init__(self, sock: socket.socket, capture: CaptureStore, channel: str, peer: str) -> None:
        self._sock = sock
        self._capture = capture
        self._channel = channel
        self._peer = peer

    def recv(self, size: int, flags: int = 0) -> bytes:
        data = self._sock.recv(size, flags)
        if data and not (flags & socket.MSG_PEEK):
            self._capture.note_raw(self._channel, "in", data, self._peer)
        return data

    def recv_into(self, buffer, nbytes: int = 0, flags: int = 0) -> int:
        read = self._sock.recv_into(buffer, nbytes, flags)
        if read and not (flags & socket.MSG_PEEK):
            self._capture.note_raw(self._channel, "in", bytes(buffer[:read]), self._peer)
        return read

    def send(self, data: bytes, flags: int = 0) -> int:
        sent = self._sock.send(data, flags)
        if sent:
            self._capture.note_raw(self._channel, "out", data[:sent], self._peer)
        return sent

    def sendall(self, data: bytes, flags: int = 0) -> None:
        self._sock.sendall(data, flags)
        if data:
            self._capture.note_raw(self._channel, "out", data, self._peer)

    def settimeout(self, timeout: float | None) -> None:
        self._sock.settimeout(timeout)

    def gettimeout(self) -> float | None:
        return self._sock.gettimeout()

    def fileno(self) -> int:
        return self._sock.fileno()

    def close(self) -> None:
        self._sock.close()

    def shutdown(self, how: int) -> None:
        self._sock.shutdown(how)

    def setsockopt(self, level: int, optname: int, value: int) -> None:
        self._sock.setsockopt(level, optname, value)

    def getsockopt(self, level: int, optname: int, buflen: int = 0) -> int | bytes:
        if buflen:
            return self._sock.getsockopt(level, optname, buflen)
        return self._sock.getsockopt(level, optname)

    def getpeername(self):
        return self._sock.getpeername()

    def getsockname(self):
        return self._sock.getsockname()

    def __getattr__(self, name: str) -> Any:
        return getattr(self._sock, name)


class TlsRecordSocket:
    def __init__(
        self,
        sock: socket.socket,
        context: ssl.SSLContext,
        capture: CaptureStore | None,
        peer: str,
    ) -> None:
        self._sock = sock
        self._capture = capture
        self._peer = peer
        self._incoming = ssl.MemoryBIO()
        self._outgoing = ssl.MemoryBIO()
        self._ssl = context.wrap_bio(self._incoming, self._outgoing, server_side=True)
        self._handshake()

    def _note(self, direction: str, data: bytes) -> None:
        if self._capture and data:
            self._capture.note_raw("mqtt", direction, data, self._peer)

    def _flush(self) -> None:
        data = self._outgoing.read()
        if data:
            self._sock.sendall(data)
            self._note("out", data)

    def _fill(self) -> bool:
        data = self._sock.recv(16384)
        if not data:
            return False
        self._note("in", data)
        self._incoming.write(data)
        return True

    def _handshake(self) -> None:
        while True:
            try:
                self._ssl.do_handshake()
                self._flush()
                return
            except ssl.SSLWantReadError:
                self._flush()
                if not self._fill():
                    raise ssl.SSLError("TLS handshake closed")
            except ssl.SSLWantWriteError:
                self._flush()

    def recv(self, size: int, flags: int = 0) -> bytes:
        del flags
        while True:
            try:
                data = self._ssl.read(size)
                self._flush()
                return data
            except ssl.SSLWantReadError:
                if not self._fill():
                    return b""
            except ssl.SSLZeroReturnError:
                return b""
            except ssl.SSLWantWriteError:
                self._flush()

    def sendall(self, data: bytes, flags: int = 0) -> None:
        del flags
        view = memoryview(data)
        while view:
            try:
                written = self._ssl.write(view)
                view = view[written:]
                self._flush()
            except ssl.SSLWantReadError:
                if not self._fill():
                    raise OSError("TLS connection closed")
            except ssl.SSLWantWriteError:
                self._flush()

    def settimeout(self, timeout: float | None) -> None:
        self._sock.settimeout(timeout)

    def gettimeout(self) -> float | None:
        return self._sock.gettimeout()

    def fileno(self) -> int:
        return self._sock.fileno()

    def close(self) -> None:
        try:
            self._sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        self._sock.close()

    def shutdown(self, how: int) -> None:
        self._sock.shutdown(how)
