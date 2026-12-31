"""TLS MQTT broker that speaks enough MQTT 3.1.1 for the Dreame robot."""

from __future__ import annotations

import logging
import socket
import ssl
import threading
from typing import Any, Callable

from . import mqtt
from .capture import CaptureSocket, CaptureStore, TlsRecordSocket
from .maps import MapStore
from .protocol import DreameProtocol
from .proxy import DEFAULT_DREAME_HOST, local_control, open_upstream, parse_tls_sni, pump_mqtt, resolve_upstream
from .state import StateStore

log = logging.getLogger("cloudless_bots.broker")


class MqttBroker:
    def __init__(
        self,
        host: str,
        port: int,
        certfile: str,
        keyfile: str,
        store: StateStore,
        maps: MapStore | None = None,
        advertise_host: str = "127.0.0.1",
        upload_port: int = 19980,
        capture: CaptureStore | None = None,
        proxy_host: str | None = None,
        proxy_port: int | None = None,
        upstream_dns: str = "1.1.1.1",
    ) -> None:
        self.host = host
        self.port = port
        self.store = store
        self.protocol = DreameProtocol(
            store,
            self.publish_to_robot,
            maps=maps,
            advertise_host=advertise_host,
            upload_port=upload_port,
        )
        self._ssl = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self._ssl.load_cert_chain(certfile, keyfile)
        self._ssl.minimum_version = ssl.TLSVersion.TLSv1_2
        self._sock: socket.socket | None = None
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._client_lock = threading.Lock()
        self._client: "ClientSession | None" = None
        self._packet_id = 1
        self.capture = capture
        self.proxy_host = proxy_host
        self.proxy_port = proxy_port
        self.upstream_dns = upstream_dns
        self.listening = False

    def start(self) -> None:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((self.host, self.port))
        sock.listen(20)
        sock.settimeout(1.0)
        self._sock = sock
        self._thread = threading.Thread(target=self._serve, name="mqtt-broker", daemon=True)
        self._thread.start()
        self.listening = True
        log.info("MQTT broker listening on %s:%s", self.host, self.port)

    def stop(self) -> None:
        self._stop.set()
        self.listening = False
        if self._sock:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None
        with self._client_lock:
            if self._client:
                self._client.close()
        if self._thread:
            self._thread.join(timeout=2)

    def publish_to_robot(self, topic: str, payload: bytes, qos: int = 1) -> None:
        with self._client_lock:
            client = self._client
            packet_id = self._next_packet_id() if qos else None
        if client is None:
            raise RuntimeError("robot is not connected")
        client.send(mqtt.publish(topic, payload, qos=qos, packet_id=packet_id))
        if self.capture:
            self.capture.note_mqtt("out", topic, payload, client.tls)

    def _next_packet_id(self) -> int:
        self._packet_id = 1 if self._packet_id >= 65535 else self._packet_id + 1
        return self._packet_id

    def _on_robot_ready(self) -> None:
        import time

        time.sleep(2)
        try:
            self.protocol.refresh(full=True)
            self.protocol.request_map()
        except Exception as exc:
            log.debug("initial robot sync failed: %s", exc)

    def _serve(self) -> None:
        assert self._sock is not None
        while not self._stop.is_set():
            try:
                raw, addr = self._sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            threading.Thread(target=self._handle_raw, args=(raw, addr), daemon=True).start()

    def _handle_raw(self, raw: socket.socket, addr) -> None:
        peer = f"{addr[0]}:{addr[1]}"
        sock: Any = raw
        try:
            first = sock.recv(1, socket.MSG_PEEK)
        except OSError:
            try:
                sock.close()
            except OSError:
                pass
            return
        if not isinstance(first, (bytes, bytearray)) or not first:
            try:
                sock.close()
            except OSError:
                pass
            return
        tls = first[0] == 0x16
        if not local_control(self.store):
            self._handle_proxy(raw, addr, tls)
            return
        if tls:
            try:
                sock = TlsRecordSocket(raw, self._ssl, self.capture, peer)
            except Exception as exc:
                log.warning("TLS handshake failed from %s: %s", addr, exc)
                try:
                    sock.close()
                except OSError:
                    pass
                return
        elif self.capture:
            sock = CaptureSocket(raw, self.capture, "mqtt", peer)
        session = ClientSession(sock, addr, self, tls=tls)
        try:
            session.run()
        finally:
            session.close()

    def _handle_proxy(self, raw: socket.socket, addr, tls: bool) -> None:
        peer = f"{addr[0]}:{addr[1]}"
        host = DEFAULT_DREAME_HOST
        if tls:
            try:
                hello = raw.recv(4096, socket.MSG_PEEK)
            except OSError:
                hello = b""
            host = parse_tls_sni(hello) or DEFAULT_DREAME_HOST
        sock: Any = raw
        try:
            if tls:
                sock = TlsRecordSocket(raw, self._ssl, self.capture, peer)
            elif self.capture:
                sock = CaptureSocket(raw, self.capture, "mqtt", peer)
            target_host = self.proxy_host or resolve_upstream(host, self.upstream_dns)
            target_port = int(self.proxy_port or self.port)
            if not target_host:
                sock.close()
                return
            upstream = open_upstream(target_host, target_port, True, host)
            result = pump_mqtt(sock, upstream, self.store, self.capture, tls=tls, peer=peer)
            if result == "local":
                session = ClientSession(sock, addr, self, tls=tls)
                try:
                    session.run(established=True)
                finally:
                    session.close()
        except Exception as exc:
            log.warning("proxy session failed from %s: %s", addr, exc)
            try:
                sock.close()
            except OSError:
                pass


class ClientSession:
    def __init__(self, sock: ssl.SSLSocket, addr, broker: MqttBroker, tls: bool = True) -> None:
        self.sock = sock
        self.addr = addr
        self.broker = broker
        self.tls = tls
        self.client_id = ""
        self.subscriptions: dict[str, int] = {}
        self._send_lock = threading.Lock()
        self._qos2: dict[int, mqtt.PublishPacket] = {}
        self._closed = False

    def run(self, established: bool = False) -> None:
        keepalive = 30
        if not established:
            first = mqtt.read_packet(self.sock, timeout=15)
            if not first or first[0] != mqtt.CONNECT:
                return
            self._note_plain("in", first)
            connect = mqtt.parse_connect(first[2])
            self.client_id = connect.client_id
            did = _did_from_client_id(connect.client_id)
            self.send(mqtt.connack())
            self.broker.store.mark_online(connect.client_id, did)
            keepalive = max(connect.keepalive, 10)
        with self.broker._client_lock:
            previous = self.broker._client
            self.broker._client = self
        if previous and previous is not self:
            previous.close()
        log.info("robot connected from %s", self.addr)
        threading.Thread(target=self.broker._on_robot_ready, name="robot-ready", daemon=True).start()
        while not self._closed:
            try:
                packet = mqtt.read_packet(self.sock, timeout=keepalive * 2)
            except socket.timeout:
                log.info("robot keepalive timeout")
                break
            except Exception as exc:
                log.info("robot connection error: %s", exc)
                break
            if packet is None:
                break
            self._note_plain("in", packet)
            self._dispatch(*packet)
        with self.broker._client_lock:
            if self.broker._client is self:
                self.broker._client = None
                self.broker.store.mark_offline()
        log.info("robot disconnected")

    def _note_plain(self, direction: str, packet: tuple[int, int, bytes]) -> None:
        if not self.broker.capture:
            return
        packet_type, flags, payload = packet
        raw = mqtt.packet(packet_type, flags, payload)
        self.broker.capture.note_raw("mqtt-plain", direction, raw, f"{self.addr[0]}:{self.addr[1]}")

    def send(self, data: bytes) -> None:
        with self._send_lock:
            if self._closed:
                raise RuntimeError("robot connection closed")
            self.sock.sendall(data)
            if self.broker.capture:
                self.broker.capture.note_raw("mqtt-plain", "out", data, f"{self.addr[0]}:{self.addr[1]}")

    def close(self) -> None:
        self._closed = True
        try:
            self.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        try:
            self.sock.close()
        except OSError:
            pass

    def _dispatch(self, packet_type: int, flags: int, payload: bytes) -> None:
        self.broker.store.touch()
        if packet_type == mqtt.PINGREQ:
            self.send(mqtt.pingresp())
            return
        if packet_type == mqtt.DISCONNECT:
            self._closed = True
            return
        if packet_type == mqtt.SUBSCRIBE:
            sub = mqtt.parse_subscribe(payload)
            granted = []
            for topic, qos in sub.topics:
                self.subscriptions[topic] = qos
                granted.append(min(qos, 1))
            self.send(mqtt.suback(sub.packet_id, granted))
            return
        if packet_type == mqtt.PUBLISH:
            pub = mqtt.parse_publish(flags, payload)
            if self.broker.capture:
                self.broker.capture.note_mqtt("in", pub.topic, pub.payload, self.tls)
            if pub.qos == 1 and pub.packet_id is not None:
                self.send(mqtt.puback(pub.packet_id))
                self.broker.protocol.handle_publish(pub.topic, pub.payload)
            elif pub.qos == 2 and pub.packet_id is not None:
                self._qos2[pub.packet_id] = pub
                self.send(mqtt.pubrec(pub.packet_id))
            else:
                self.broker.protocol.handle_publish(pub.topic, pub.payload)
            return
        if packet_type == mqtt.PUBREL:
            packet_id = int.from_bytes(payload[:2], "big")
            pub = self._qos2.pop(packet_id, None)
            self.send(mqtt.pubcomp(packet_id))
            if pub:
                if self.broker.capture:
                    self.broker.capture.note_mqtt("in", pub.topic, pub.payload, self.tls)
                self.broker.protocol.handle_publish(pub.topic, pub.payload)
            return
        if packet_type in {mqtt.PUBACK, mqtt.PUBREC, mqtt.PUBCOMP}:
            return
        if packet_type == mqtt.UNSUBSCRIBE:
            return


def _did_from_client_id(client_id: str) -> str | None:
    if client_id.startswith("device_"):
        return client_id.split("_", 1)[1]
    return None
