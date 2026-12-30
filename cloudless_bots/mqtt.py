"""Minimal MQTT 3.1.1 codec used by the local Dreame broker."""

from __future__ import annotations

from dataclasses import dataclass, field


CONNECT = 1
CONNACK = 2
PUBLISH = 3
PUBACK = 4
PUBREC = 5
PUBREL = 6
PUBCOMP = 7
SUBSCRIBE = 8
SUBACK = 9
UNSUBSCRIBE = 10
UNSUBACK = 11
PINGREQ = 12
PINGRESP = 13
DISCONNECT = 14


def encode_remaining_length(length: int) -> bytes:
    out = bytearray()
    while True:
        byte = length % 128
        length //= 128
        if length:
            byte |= 0x80
        out.append(byte)
        if not length:
            return bytes(out)


def decode_remaining_length(buf: bytes, offset: int = 1) -> tuple[int, int]:
    multiplier = 1
    value = 0
    while True:
        if offset >= len(buf):
            raise ValueError("truncated remaining length")
        byte = buf[offset]
        offset += 1
        value += (byte & 0x7F) * multiplier
        if (byte & 0x80) == 0:
            return value, offset
        multiplier *= 128
        if multiplier > 128**3:
            raise ValueError("malformed remaining length")


def encode_utf8(text: str) -> bytes:
    data = text.encode("utf-8")
    return len(data).to_bytes(2, "big") + data


def decode_utf8(buf: bytes, offset: int) -> tuple[str, int]:
    if offset + 2 > len(buf):
        raise ValueError("truncated utf8 length")
    length = int.from_bytes(buf[offset : offset + 2], "big")
    offset += 2
    if offset + length > len(buf):
        raise ValueError("truncated utf8 payload")
    return buf[offset : offset + length].decode("utf-8", "replace"), offset + length


def packet(packet_type: int, flags: int, payload: bytes) -> bytes:
    header = bytes([(packet_type << 4) | (flags & 0x0F)])
    return header + encode_remaining_length(len(payload)) + payload


@dataclass
class ConnectPacket:
    client_id: str
    keepalive: int
    username: str | None = None
    password: bytes | None = None
    clean_session: bool = True


@dataclass
class PublishPacket:
    topic: str
    payload: bytes
    qos: int = 0
    retain: bool = False
    packet_id: int | None = None
    dup: bool = False


@dataclass
class SubscribePacket:
    packet_id: int
    topics: list[tuple[str, int]] = field(default_factory=list)


def parse_connect(payload: bytes) -> ConnectPacket:
    proto, offset = decode_utf8(payload, 0)
    if proto != "MQTT":
        raise ValueError(f"unsupported protocol {proto!r}")
    if offset + 4 > len(payload):
        raise ValueError("truncated CONNECT")
    level = payload[offset]
    flags = payload[offset + 1]
    keepalive = int.from_bytes(payload[offset + 2 : offset + 4], "big")
    offset += 4
    if level != 4:
        raise ValueError(f"unsupported MQTT level {level}")
    client_id, offset = decode_utf8(payload, offset)
    if flags & 0x04:
        _, offset = decode_utf8(payload, offset)
        if offset + 2 > len(payload):
            raise ValueError("truncated will payload length")
        will_len = int.from_bytes(payload[offset : offset + 2], "big")
        offset += 2 + will_len
    username = None
    password = None
    if flags & 0x80:
        username, offset = decode_utf8(payload, offset)
    if flags & 0x40:
        if offset + 2 > len(payload):
            raise ValueError("truncated password length")
        plen = int.from_bytes(payload[offset : offset + 2], "big")
        offset += 2
        password = payload[offset : offset + plen]
    return ConnectPacket(
        client_id=client_id,
        keepalive=keepalive,
        username=username,
        password=password,
        clean_session=bool(flags & 0x02),
    )


def parse_publish(flags: int, payload: bytes) -> PublishPacket:
    topic, offset = decode_utf8(payload, 0)
    qos = (flags >> 1) & 0x03
    packet_id = None
    if qos:
        if offset + 2 > len(payload):
            raise ValueError("truncated publish packet id")
        packet_id = int.from_bytes(payload[offset : offset + 2], "big")
        offset += 2
    return PublishPacket(
        topic=topic,
        payload=payload[offset:],
        qos=qos,
        retain=bool(flags & 0x01),
        packet_id=packet_id,
        dup=bool(flags & 0x08),
    )


def parse_subscribe(payload: bytes) -> SubscribePacket:
    if len(payload) < 2:
        raise ValueError("truncated SUBSCRIBE")
    packet_id = int.from_bytes(payload[0:2], "big")
    offset = 2
    topics: list[tuple[str, int]] = []
    while offset < len(payload):
        topic, offset = decode_utf8(payload, offset)
        if offset >= len(payload):
            raise ValueError("truncated SUBSCRIBE qos")
        topics.append((topic, payload[offset] & 0x03))
        offset += 1
    return SubscribePacket(packet_id=packet_id, topics=topics)


def connack(session_present: bool = False, return_code: int = 0) -> bytes:
    return packet(CONNACK, 0, bytes([1 if session_present else 0, return_code]))


def suback(packet_id: int, granted: list[int]) -> bytes:
    payload = packet_id.to_bytes(2, "big") + bytes(granted)
    return packet(SUBACK, 0, payload)


def puback(packet_id: int) -> bytes:
    return packet(PUBACK, 0, packet_id.to_bytes(2, "big"))


def pubrec(packet_id: int) -> bytes:
    return packet(PUBREC, 0, packet_id.to_bytes(2, "big"))


def pubrel(packet_id: int) -> bytes:
    return packet(PUBREL, 0x02, packet_id.to_bytes(2, "big"))


def pubcomp(packet_id: int) -> bytes:
    return packet(PUBCOMP, 0, packet_id.to_bytes(2, "big"))


def pingresp() -> bytes:
    return packet(PINGRESP, 0, b"")


def publish(topic: str, payload: bytes, qos: int = 1, packet_id: int | None = None, retain: bool = False) -> bytes:
    flags = ((qos & 0x03) << 1) | (1 if retain else 0)
    body = encode_utf8(topic)
    if qos:
        if packet_id is None:
            raise ValueError("packet_id required for QoS > 0")
        body += packet_id.to_bytes(2, "big")
    body += payload
    return packet(PUBLISH, flags, body)


def read_packet(sock, timeout: float | None = None) -> tuple[int, int, bytes] | None:
    if timeout is not None:
        sock.settimeout(timeout)
    header = _recv_exact(sock, 1)
    if not header:
        return None
    remaining = 0
    multiplier = 1
    while True:
        raw = _recv_exact(sock, 1)
        if not raw:
            return None
        byte = raw[0]
        remaining += (byte & 0x7F) * multiplier
        if (byte & 0x80) == 0:
            break
        multiplier *= 128
        if multiplier > 128**3:
            raise ValueError("malformed remaining length")
    payload = _recv_exact(sock, remaining) if remaining else b""
    if payload is None:
        return None
    return (header[0] >> 4) & 0x0F, header[0] & 0x0F, payload


def _recv_exact(sock, size: int) -> bytes | None:
    buf = bytearray()
    while len(buf) < size:
        chunk = sock.recv(size - len(buf))
        if not chunk:
            return None
        buf.extend(chunk)
    return bytes(buf)
