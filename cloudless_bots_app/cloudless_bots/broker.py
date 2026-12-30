"""TLS MQTT broker that speaks enough MQTT 3.1.1 for the Dreame robot."""

from __future__ import annotations

import logging
import socket
import ssl
import threading
from typing import Callable

from . import mqtt
from .maps import MapStore
from .protocol import DreameProtocol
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

    def start(self) -> None:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((self.host, self.port))
        sock.listen(20)
        sock.settimeout(1.0)
        self._sock = sock
        self._thread = threading.Thread(target=self._serve, name="mqtt-broker", daemon=True)
        self._thread.start()
        log.info("MQTT broker listening on %s:%s", self.host, self.port)

    def stop(self) -> None:
        self._stop.set()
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
        try:
            tls = self._ssl.wrap_socket(raw, server_side=True)
        except Exception as exc:
            log.warning("TLS handshake failed from %s: %s", addr, exc)
            try:
                raw.close()
            except OSError:
                pass
            return
        session = ClientSession(tls, addr, self)
        try:
            session.run()
        finally:
            session.close()


class ClientSession:
    def __init__(self, sock: ssl.SSLSocket, addr, broker: MqttBroker) -> None:
        self.sock = sock
        self.addr = addr
        self.broker = broker
        self.client_id = ""
        self.subscriptions: dict[str, int] = {}
        self._send_lock = threading.Lock()
        self._qos2: dict[int, mqtt.PublishPacket] = {}
        self._closed = False

    def run(self) -> None:
        first = mqtt.read_packet(self.sock, timeout=15)
        if not first or first[0] != mqtt.CONNECT:
            return
        connect = mqtt.parse_connect(first[2])
        self.client_id = connect.client_id
        did = _did_from_client_id(connect.client_id)
        self.send(mqtt.connack())
        with self.broker._client_lock:
            previous = self.broker._client
            self.broker._client = self
        if previous and previous is not self:
            previous.close()
        self.broker.store.mark_online(connect.client_id, did)
        log.info("robot connected from %s", self.addr)
        threading.Thread(target=self.broker._on_robot_ready, name="robot-ready", daemon=True).start()
        keepalive = max(connect.keepalive, 10)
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
            self._dispatch(*packet)
        with self.broker._client_lock:
            if self.broker._client is self:
                self.broker._client = None
                self.broker.store.mark_offline()
        log.info("robot disconnected")

    def send(self, data: bytes) -> None:
        with self._send_lock:
            if self._closed:
                raise RuntimeError("robot connection closed")
            self.sock.sendall(data)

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
