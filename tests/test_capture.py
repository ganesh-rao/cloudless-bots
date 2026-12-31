"""Unsupported-model capture tests."""

from __future__ import annotations

import json
import socket
import ssl
import tempfile
import time
import unittest
import zipfile
from io import BytesIO
from pathlib import Path
from unittest.mock import MagicMock, patch
from urllib.request import Request, urlopen

from tests.helpers import CERT, KEY, ROOT, close_http_error, free_port

from cloudless_bots import mqtt
from cloudless_bots.broker import MqttBroker
from cloudless_bots.capture import (
    CaptureSocket,
    CaptureStore,
    PacketSniffer,
    TlsRecordSocket,
    frame_matches,
    write_pcap,
)
from cloudless_bots.dns import DnsServer
from cloudless_bots.maps import MapStore
from cloudless_bots.setup import SetupServer, build_setup_status
from cloudless_bots.state import StateStore
from cloudless_bots.uploads import UploadServer
from tests.test_proxy import FakeCloud


def _connect_payload(client_id: str = "device_123456789") -> bytes:
    payload = mqtt.encode_utf8("MQTT") + bytes([4, 0xC2, 0, 30])
    payload += mqtt.encode_utf8(client_id)
    payload += mqtt.encode_utf8("local")
    payload += mqtt.encode_utf8("secret")
    return payload


def _tls_socket(port: int) -> ssl.SSLSocket:
    raw = socket.create_connection(("127.0.0.1", port), timeout=5)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    return ctx.wrap_socket(raw)


def _plain_socket(port: int) -> socket.socket:
    return socket.create_connection(("127.0.0.1", port), timeout=5)


def _mqtt_connect(sock) -> None:
    sock.sendall(mqtt.packet(mqtt.CONNECT, 0, _connect_payload()))
    packet = mqtt.read_packet(sock, timeout=5)
    if not packet or packet[0] != mqtt.CONNACK:
        raise AssertionError(f"expected CONNACK, got {packet}")


def _publish(sock, topic: str, payload: dict) -> None:
    body = json.dumps(payload).encode()
    sock.sendall(mqtt.publish(topic, body, qos=1, packet_id=1))


class CaptureStoreTests(unittest.TestCase):
    def test_records_full_data_without_stripping(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = StateStore()
            capture = CaptureStore(Path(tmp) / "captures")
            capture.start()
            store.update_properties(
                [
                    {"siid": 1, "piid": 5, "value": "token-keep-me", "code": 0},
                    {"siid": 99, "piid": 17, "value": "r2228d,4.3.9_1", "code": 0},
                ]
            )
            store.set_identity(did="123", model="r2228d", firmware="4.3.9_1")
            capture.note_mqtt("in", "/status/123/", b'{"secret":"keep"}', tls=True)
            capture.note_raw("mqtt", "in", b"\x16\x03\x01tls-bytes", peer="10.0.0.8")
            capture.note_dns(b"dns-query", ("10.0.0.8", 5353), b"dns-reply")
            capture.note_upload("ali_dreame/local/1/9", b"map-bytes")
            capture.note_packet(b"\x00" * 14 + b"packet")
            capture.sync(store)
            status = capture.status()
            self.assertTrue(status["keeping"])
            self.assertEqual(status["model"], "dreame.vacuum.r2228d")
            archive = capture.zip_bytes()
            capture.stop()

        with zipfile.ZipFile(BytesIO(archive)) as zipped:
            names = set(zipped.namelist())
            self.assertIn("manifest.json", names)
            self.assertIn("status.json", names)
            self.assertIn("mqtt.jsonl", names)
            self.assertIn("raw.jsonl", names)
            self.assertIn("dns.jsonl", names)
            self.assertIn("uploads/ali_dreame/local/1/9", names)
            self.assertIn("traffic.pcap", names)
            saved = json.loads(zipped.read("status.json"))
            self.assertEqual(saved["properties"]["1.5"], "token-keep-me")
            self.assertEqual(saved["properties"]["99.17"], "r2228d,4.3.9_1")
            mqtt_log = zipped.read("mqtt.jsonl").decode()
            self.assertIn("keep", mqtt_log)
            raw_log = zipped.read("raw.jsonl").decode()
            self.assertIn("tls-bytes", raw_log)
            self.assertEqual(zipped.read("uploads/ali_dreame/local/1/9"), b"map-bytes")
            pcap = zipped.read("traffic.pcap")
            self.assertEqual(pcap[:4], b"\xd4\xc3\xb2\xa1")

    def test_supported_model_does_not_keep_a_download(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = StateStore()
            capture = CaptureStore(Path(tmp) / "captures")
            capture.start()
            store.set_identity(model="r2469a")
            capture.note_mqtt("in", "/status/1/", b"{}", tls=True)
            capture.sync(store)
            self.assertFalse(capture.status()["keeping"])
            self.assertIsNone(capture.zip_bytes())
            capture.stop()

    def test_write_pcap_and_sniffer_errors(self) -> None:
        blob = write_pcap([b"abcd", b"efghijkl"])
        self.assertEqual(blob[:4], b"\xd4\xc3\xb2\xa1")
        self.assertGreater(len(blob), 24)

        sniffer = PacketSniffer(lambda _frame: None, ports={19973, 53})
        fake = MagicMock()
        fake.recv.side_effect = [b"frame-one", OSError("stop")]
        with patch("cloudless_bots.capture.socket.socket", return_value=fake):
            sniffer._sock = fake
            sniffer._stop.clear()
            sniffer._serve()
            sniffer.stop()
        fake.close.assert_called()

        denied = PacketSniffer(lambda _frame: None, ports={19973})
        with patch("cloudless_bots.capture.socket.socket", side_effect=PermissionError("no raw")):
            denied.start()
        self.assertFalse(denied.running)
        self.assertIn("no raw", denied.error or "")
        denied.stop()

        live = PacketSniffer(lambda _frame: None, ports={19973})
        sock = MagicMock()
        sock.recv.side_effect = socket.timeout()
        with patch("cloudless_bots.capture.socket.socket", return_value=sock):
            live.start()
            self.assertTrue(live.running)
            live._stop.set()
            live.stop()

    def test_unknown_model_keeps_buffering_without_a_download(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = StateStore()
            capture = CaptureStore(Path(tmp) / "captures")
            with patch("cloudless_bots.capture.socket.socket", side_effect=PermissionError("no raw")):
                capture.start({19973, 19980, 53})
            capture.note_mqtt("in", "/status/1/", b'{"pending":true}', tls=True)
            capture.note_raw("mqtt", "in", b"", peer="10.0.0.8")
            capture.note_packet(b"")
            capture.sync(store)
            self.assertFalse(capture.status()["keeping"])
            self.assertIsNone(capture.zip_bytes())
            self.assertTrue(capture.pcap_error)
            store.set_identity(model="r2228d")
            capture.sync(store)
            archive = capture.zip_bytes()
            capture.stop()
        self.assertIsNotNone(archive)
        with zipfile.ZipFile(BytesIO(archive or b"")) as zipped:
            self.assertIn("pending", zipped.read("mqtt.jsonl").decode())

    def test_frame_matches_and_socket_wrappers(self) -> None:
        self.assertFalse(frame_matches(b"short", {53}))
        self.assertFalse(frame_matches(b"\x00" * 14 + b"\x86\xdd" + b"\x00" * 20, {53}))
        ip_udp = bytes([0x45, 0, 0, 28, 0, 0, 0, 0, 64, 17, 0, 0]) + b"\x00" * 8
        vlan = b"\x00" * 12 + b"\x81\x00\x00\x01\x08\x00" + ip_udp
        vlan += (5353).to_bytes(2, "big") + (53).to_bytes(2, "big")
        self.assertTrue(frame_matches(vlan, {53}))
        bad_ihl = b"\x00" * 12 + b"\x08\x00" + bytes([0x40]) + b"\x00" * 24
        self.assertFalse(frame_matches(bad_ihl, {53}))
        ip_icmp = bytes([0x45, 0, 0, 28, 0, 0, 0, 0, 64, 1, 0, 0]) + b"\x00" * 8
        icmp = b"\x00" * 12 + b"\x08\x00" + ip_icmp + b"\x00" * 8
        self.assertFalse(frame_matches(icmp, {53}))
        ip_tcp = bytes([0x45, 0, 0, 28, 0, 0, 0, 0, 64, 6, 0, 0]) + b"\x00" * 8
        tcp = b"\x00" * 12 + b"\x08\x00" + ip_tcp
        tcp += (1234).to_bytes(2, "big") + (19973).to_bytes(2, "big")
        self.assertTrue(frame_matches(tcp, {19973}))
        other = b"\x00" * 12 + b"\x08\x00" + ip_tcp
        other += (1234).to_bytes(2, "big") + (80).to_bytes(2, "big")
        self.assertFalse(frame_matches(other, {19973}))
        truncated_vlan = b"\x00" * 12 + b"\x81\x00" + b"\x00" * 10
        self.assertFalse(frame_matches(truncated_vlan, {53}))

        left, right = socket.socketpair()
        try:
            capture = CaptureStore(Path(tempfile.mkdtemp()) / "captures")
            wrapped = CaptureSocket(left, capture, "mqtt", "peer")
            wrapped.settimeout(1)
            self.assertEqual(wrapped.gettimeout(), 1)
            self.assertGreaterEqual(wrapped.fileno(), 0)
            wrapped.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
            self.assertEqual(wrapped.getsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE), 1)
            self.assertIsInstance(wrapped.getsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 4), bytes)
            self.assertEqual(wrapped.getsockname(), left.getsockname())
            self.assertEqual(wrapped.getpeername(), left.getpeername())
            right.sendall(b"abcd")
            self.assertEqual(wrapped.recv(2, socket.MSG_PEEK), b"ab")
            buf = bytearray(2)
            self.assertEqual(wrapped.recv_into(buf), 2)
            self.assertEqual(bytes(buf), b"ab")
            self.assertEqual(wrapped.recv(8), b"cd")
            self.assertEqual(wrapped.send(b"xy"), 2)
            wrapped.sendall(b"z")
            wrapped.sendall(b"")
            self.assertEqual(right.recv(8), b"xyz")
            wrapped.shutdown(socket.SHUT_WR)
            self.assertEqual(wrapped.family, left.family)
            wrapped.close()
        finally:
            right.close()

        sniffer = PacketSniffer(lambda _frame: None, ports={19973})
        sniffer._serve()
        broken = PacketSniffer(lambda _frame: None, ports={19973})
        sock = MagicMock()
        sock.close.side_effect = OSError("close")
        broken._sock = sock
        broken.stop()
        failed = PacketSniffer(lambda _frame: None, ports={19973})
        with patch("cloudless_bots.capture.socket.socket", side_effect=OSError("raw down")):
            failed.start()
        self.assertIn("raw down", failed.error)

        timeout_sniffer = PacketSniffer(lambda _frame: None, ports={19973})
        timeout_sock = MagicMock()
        timeout_sock.recv.side_effect = [socket.timeout(), OSError("stop")]
        timeout_sniffer._sock = timeout_sock
        timeout_sniffer._stop.clear()
        timeout_sniffer._serve()

        matched: list[bytes] = []
        match_sniffer = PacketSniffer(matched.append, ports={19973})
        match_sock = MagicMock()
        frame = b"\x00" * 12 + b"\x08\x00" + bytes([0x45, 0, 0, 28, 0, 0, 0, 0, 64, 6, 0, 0]) + b"\x00" * 8
        frame += (1234).to_bytes(2, "big") + (19973).to_bytes(2, "big")
        match_sock.recv.side_effect = [frame, b"nope", OSError("stop")]
        match_sniffer._sock = match_sock
        match_sniffer._stop.clear()
        match_sniffer._serve()
        self.assertEqual(matched, [frame])

        left, right = socket.socketpair()
        try:
            capture = CaptureStore(Path(tempfile.mkdtemp()) / "captures")
            wrapped = CaptureSocket(left, capture, "mqtt", "peer")
            self.assertEqual(wrapped.send(b""), 0)
            peek_buf = bytearray(2)
            right.sendall(b"zz")
            self.assertEqual(wrapped.recv_into(peek_buf, 2, socket.MSG_PEEK), 2)
            right.close()
            self.assertEqual(wrapped.recv(4), b"zz")
            self.assertEqual(wrapped.recv_into(bytearray(4)), 0)
            wrapped.close()
        finally:
            if right.fileno() >= 0:
                right.close()

    def test_tls_record_socket_error_paths(self) -> None:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(str(CERT), str(KEY))
        left, right = socket.socketpair()
        try:
            right.close()
            with self.assertRaises(ssl.SSLError):
                TlsRecordSocket(left, context, None, "peer")
        finally:
            left.close()

        capture = CaptureStore(Path(tempfile.mkdtemp()) / "captures")
        client_raw, server_raw = socket.socketpair()
        client_raw.settimeout(2)
        server_raw.settimeout(2)
        holder: dict[str, TlsRecordSocket] = {}

        def serve() -> None:
            holder["tls"] = TlsRecordSocket(server_raw, context, capture, "peer")

        thread = __import__("threading").Thread(target=serve)
        thread.start()
        client_ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        client_ctx.check_hostname = False
        client_ctx.verify_mode = ssl.CERT_NONE
        client = client_ctx.wrap_socket(client_raw)
        thread.join(timeout=2)
        tls = holder["tls"]
        tls.settimeout(1)
        self.assertEqual(tls.gettimeout(), 1)
        client.sendall(b"hello-tls")
        self.assertEqual(tls.recv(32), b"hello-tls")
        tls.sendall(b"reply-tls")
        self.assertEqual(client.recv(32), b"reply-tls")
        client.close()
        self.assertEqual(tls.recv(8), b"")
        tls.sendall(b"")
        tls.shutdown(socket.SHUT_RDWR)
        tls.close()

        client_raw, server_raw = socket.socketpair()
        client_raw.settimeout(2)
        server_raw.settimeout(2)
        holder = {}
        thread = __import__("threading").Thread(
            target=lambda: holder.setdefault("tls", TlsRecordSocket(server_raw, context, capture, "peer"))
        )
        thread.start()
        client = client_ctx.wrap_socket(client_raw)
        thread.join(timeout=2)
        tls = holder["tls"]
        client.close()
        with self.assertRaises(OSError):
            tls.sendall(b"after-close")
        tls.close()

        context = MagicMock()
        sslobj = MagicMock()
        sslobj.do_handshake.side_effect = [ssl.SSLWantWriteError(), None]
        context.wrap_bio.return_value = sslobj
        left, right = socket.socketpair()
        try:
            TlsRecordSocket(left, context, None, "peer")
        finally:
            left.close()
            right.close()

        client_raw, server_raw = socket.socketpair()
        client_raw.settimeout(2)
        server_raw.settimeout(2)
        holder = {}
        real = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        real.load_cert_chain(str(CERT), str(KEY))
        thread = __import__("threading").Thread(
            target=lambda: holder.setdefault("tls", TlsRecordSocket(server_raw, real, capture, "peer"))
        )
        thread.start()
        client = client_ctx.wrap_socket(client_raw)
        thread.join(timeout=2)
        tls = holder["tls"]
        mock_ssl = MagicMock()
        mock_ssl.read.side_effect = [ssl.SSLWantWriteError(), ssl.SSLZeroReturnError()]
        tls._ssl = mock_ssl
        tls._flush = MagicMock()
        self.assertEqual(tls.recv(8), b"")

        writes = {"n": 0}

        def write_once(view: memoryview) -> int:
            writes["n"] += 1
            if writes["n"] == 1:
                raise ssl.SSLWantWriteError()
            if writes["n"] == 2:
                raise ssl.SSLWantReadError()
            return len(view)

        mock_ssl.write.side_effect = write_once
        tls._fill = lambda: True
        tls.sendall(b"abcd")

        mock_ssl.write.side_effect = ssl.SSLWantReadError()
        tls._fill = lambda: False
        with self.assertRaises(OSError):
            tls.sendall(b"closed")
        tls.close()
        client.close()


class CaptureBrokerTests(unittest.TestCase):
    def test_tls_and_plain_mqtt_are_both_captured(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = StateStore()
            capture = CaptureStore(Path(tmp) / "captures")
            capture.start()
            mqtt_port = free_port()
            cloud_port = free_port()
            cloud = FakeCloud(cloud_port)
            cloud.start()
            broker = MqttBroker(
                "127.0.0.1",
                mqtt_port,
                str(CERT),
                str(KEY),
                store,
                capture=capture,
                proxy_host="127.0.0.1",
                proxy_port=cloud_port,
            )
            broker.start()
            try:
                tls = _tls_socket(mqtt_port)
                _mqtt_connect(tls)
                _publish(
                    tls,
                    "/status/123456789/",
                    {
                        "did": "123456789",
                        "data": {
                            "method": "_otc.info",
                            "params": {"params": {"model": "r2228d", "fw_ver": "9"}},
                        },
                    },
                )
                time.sleep(0.2)
                tls.close()

                plain = _plain_socket(mqtt_port)
                _mqtt_connect(plain)
                _publish(
                    plain,
                    "/status/123456789/",
                    {"did": "123456789", "data": {"method": "properties_changed", "params": []}},
                )
                cloud.send_command("/ctrl/123456789/", {"cmd": "keep"})
                deadline = time.time() + 3
                saw_keep = False
                while time.time() < deadline:
                    packet = mqtt.read_packet(plain, timeout=1)
                    if packet and packet[0] == mqtt.PUBLISH:
                        pub = mqtt.parse_publish(packet[1], packet[2])
                        if b"keep" in pub.payload:
                            saw_keep = True
                            break
                self.assertTrue(saw_keep)
                time.sleep(0.2)
                plain.close()
                capture.sync(store)
                archive = capture.zip_bytes()
            finally:
                broker.stop()
                capture.stop()
                cloud.stop()

        self.assertIsNotNone(archive)
        with zipfile.ZipFile(BytesIO(archive or b"")) as zipped:
            mqtt_log = zipped.read("mqtt.jsonl").decode()
            raw_log = zipped.read("raw.jsonl").decode()
            self.assertIn("r2228d", mqtt_log)
            self.assertIn('"tls":true', mqtt_log)
            self.assertIn('"tls":false', mqtt_log)
            self.assertIn("keep", mqtt_log)
            self.assertIn("secret", raw_log)
            self.assertIn("mqtt", raw_log)

    def test_failed_tls_handshake_bytes_are_kept(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = StateStore()
            capture = CaptureStore(Path(tmp) / "captures")
            capture.start()
            mqtt_port = free_port()
            cloud_port = free_port()
            cloud = FakeCloud(cloud_port)
            cloud.start()
            broker = MqttBroker(
                "127.0.0.1",
                mqtt_port,
                str(CERT),
                str(KEY),
                store,
                capture=capture,
                proxy_host="127.0.0.1",
                proxy_port=cloud_port,
            )
            broker.start()
            try:
                sock = _plain_socket(mqtt_port)
                sock.sendall(b"\x16\x03\x01\x00\x05hello")
                time.sleep(0.2)
                sock.close()
                store.set_identity(model="r2228d")
                capture.sync(store)
                archive = capture.zip_bytes()
            finally:
                broker.stop()
                capture.stop()
                cloud.stop()
        self.assertIsNotNone(archive)
        with zipfile.ZipFile(BytesIO(archive or b"")) as zipped:
            raw_log = zipped.read("raw.jsonl").decode()
            self.assertIn("hello", raw_log)

    def test_non_bytes_peek_does_not_hang(self) -> None:
        store = StateStore()
        broker = MqttBroker("127.0.0.1", free_port(), str(CERT), str(KEY), store)
        raw = MagicMock()
        raw.recv.return_value = MagicMock()
        raw.close.side_effect = OSError("close")
        broker._handle_raw(raw, ("127.0.0.1", 1))
        raw.close.assert_called()

        empty = MagicMock()
        empty.recv.return_value = b""
        broker._handle_raw(empty, ("127.0.0.1", 2))
        empty.close.assert_called()

        failed = MagicMock()
        failed.recv.return_value = b"\x16"
        failed.close.side_effect = OSError("close")
        with patch("cloudless_bots.broker.TlsRecordSocket", side_effect=ssl.SSLError("bad tls")):
            broker._handle_raw(failed, ("127.0.0.1", 3))
        failed.close.assert_called()


class CaptureServiceTests(unittest.TestCase):
    def test_dns_and_uploads_are_captured(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = StateStore()
            store.set_identity(model="r2228d")
            capture = CaptureStore(Path(tmp) / "captures")
            capture.start()
            dns_port = free_port()
            upload_port = free_port()
            dns = DnsServer("127.0.0.1", dns_port, "127.0.0.1", "1.1.1.1", capture=capture)
            maps = MapStore(Path(tmp) / "maps")
            uploads = UploadServer("127.0.0.1", upload_port, maps, capture=capture)
            dns.start()
            uploads.start()
            try:
                query = _dns_query("10000.mt.eu.iot.dreame.tech")
                sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                sock.settimeout(2)
                sock.sendto(query, ("127.0.0.1", dns_port))
                sock.recvfrom(2048)
                sock.close()
                req = Request(
                    f"http://127.0.0.1:{upload_port}/upload/ali_dreame/local/1/9",
                    data=b"full-map",
                    method="PUT",
                )
                with urlopen(req, timeout=3) as response:
                    self.assertEqual(response.status, 200)
                bad = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                bad.sendto(b"short", ("127.0.0.1", dns_port))
                bad.close()
                time.sleep(0.1)
                with patch.object(dns, "_handle", side_effect=RuntimeError("dns boom")):
                    boom = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                    boom.sendto(b"boom-query-bytes", ("127.0.0.1", dns_port))
                    boom.close()
                    time.sleep(0.1)
                capture.sync(store)
                archive = capture.zip_bytes()
            finally:
                uploads.stop()
                dns.stop()
                capture.stop()
        self.assertIsNotNone(archive)
        with zipfile.ZipFile(BytesIO(archive or b"")) as zipped:
            self.assertIn("dns.jsonl", zipped.namelist())
            dns_log = zipped.read("dns.jsonl").decode("latin-1")
            self.assertIn("short", dns_log)
            self.assertIn("boom-query-bytes", dns_log)
            self.assertEqual(zipped.read("uploads/ali_dreame/local/1/9"), b"full-map")

    def test_setup_page_offers_capture_download_for_untested_models(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = StateStore()
            store.mark_online("device_1", "1")
            store.set_identity(model="r2228d")
            capture = CaptureStore(Path(tmp) / "captures")
            capture.start()
            capture.note_mqtt("in", "/status/1/", b'{"model":"r2228d"}', tls=True)
            capture.sync(store)
            config = {
                "advertise_host": "127.0.0.1",
                "mqtt_port": free_port(),
                "api_port": free_port(),
                "upload_port": free_port(),
                "dns_enabled": False,
            }
            status = build_setup_status(config, store, None, capture)
            self.assertTrue(status["capture"]["keeping"])
            self.assertIn("network data", status["capture"]["disclaimer"])
            port = free_port()
            server = SetupServer("127.0.0.1", port, config, store, None, capture)
            server.start()
            try:
                with urlopen(f"http://127.0.0.1:{port}/", timeout=3) as response:
                    page = response.read().decode()
                self.assertIn("Help add this robot", page)
                self.assertIn("Download capture", page)
                with urlopen(f"http://127.0.0.1:{port}/setup/capture.zip", timeout=3) as response:
                    blob = response.read()
                    self.assertEqual(response.headers.get_content_type(), "application/zip")
                with zipfile.ZipFile(BytesIO(blob)) as zipped:
                    self.assertIn("mqtt.jsonl", zipped.namelist())
            finally:
                server.stop()
                capture.stop()

            store.set_identity(model="r2469a")
            capture.sync(store)
            hidden = build_setup_status(config, store, None, capture)
            self.assertFalse(hidden["capture"]["keeping"])
            server = SetupServer("127.0.0.1", port, config, store, None, capture)
            # port may still be in TIME_WAIT; use a fresh port
            server.stop()
            port = free_port()
            server = SetupServer("127.0.0.1", port, config, store, None, capture)
            server.start()
            try:
                with self.assertRaises(Exception) as raised:
                    urlopen(f"http://127.0.0.1:{port}/setup/capture.zip", timeout=3)
                self.assertEqual(close_http_error(raised), 404)
            finally:
                server.stop()

            bare = SetupServer("127.0.0.1", free_port(), config, store, None)
            bare.start()
            try:
                with self.assertRaises(Exception) as raised:
                    urlopen(f"http://127.0.0.1:{bare.port}/setup/capture.zip", timeout=3)
                self.assertEqual(close_http_error(raised), 404)
            finally:
                bare.stop()


def _dns_query(name: str) -> bytes:
    header = b"\x12\x34\x01\x00\x00\x01\x00\x00\x00\x00\x00\x00"
    question = b"".join(bytes([len(part)]) + part.encode() for part in name.split(".")) + b"\x00"
    return header + question + b"\x00\x01\x00\x01"


if __name__ == "__main__":
    unittest.main()
