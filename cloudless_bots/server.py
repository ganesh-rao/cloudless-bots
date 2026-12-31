#!/usr/bin/env python3
"""Run the Cloudless Bots local service."""

from __future__ import annotations

import argparse
import json
import logging
import os
import signal
import sys
import time
from pathlib import Path

from .api import ApiServer
from .broker import MqttBroker
from .capture import CaptureStore
from .dns import DnsServer
from .history import HistoryStore
from .maps import MapStore
from .proxy import EXTRA_PROXY_PORTS, CloudProxy, local_control
from .setup import SetupServer
from .state import StateStore
from .uploads import UploadServer

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG = ROOT / "config.json"


def load_config(path: Path) -> dict:
    data = {
        "advertise_host": "",
        "bind": "0.0.0.0",
        "mqtt_port": 19973,
        "api_host": "0.0.0.0",
        "api_port": 8787,
        "dns_enabled": True,
        "dns_port": 53,
        "upstream_dns": "192.168.1.1",
        "certfile": str(ROOT / "certs" / "server_chain.pem"),
        "keyfile": str(ROOT / "certs" / "server.key"),
        "refresh_seconds": 30,
        "upload_host": "0.0.0.0",
        "upload_port": 19980,
        "data_dir": str(ROOT / "data"),
        "setup_enabled": True,
        "setup_host": "127.0.0.1",
        "setup_port": 8788,
        "dns_note": "",
    }
    if path.exists():
        data.update(json.loads(path.read_text()))
    if not data.get("advertise_host"):
        data["advertise_host"] = _guess_lan_ip()
    for key in ("certfile", "keyfile", "data_dir"):
        value = Path(data[key])
        if not value.is_absolute():
            data[key] = str((path.parent if path.exists() else ROOT) / value)
    return data


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Cloudless Bots for Home Assistant")
    parser.add_argument("--config", default=str(DEFAULT_CONFIG))
    parser.add_argument("--no-dns", action="store_true")
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=os.environ.get("CLOUDLESS_BOTS_LOG", "INFO"),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    config = load_config(Path(args.config))
    if args.no_dns:
        config["dns_enabled"] = False

    store = StateStore()
    maps = MapStore(Path(config["data_dir"]) / "maps")
    history = HistoryStore(Path(config["data_dir"]) / "history.json")
    capture = CaptureStore(Path(config["data_dir"]) / "captures")
    capture.start(
        {
            int(config["mqtt_port"]),
            int(config["upload_port"]),
            int(config.get("dns_port") or 53),
            *(int(port) for port in (config.get("proxy_ports") or EXTRA_PROXY_PORTS)),
        }
    )
    broker = MqttBroker(
        host=config["bind"],
        port=int(config["mqtt_port"]),
        certfile=config["certfile"],
        keyfile=config["keyfile"],
        store=store,
        maps=maps,
        advertise_host=config["advertise_host"],
        upload_port=int(config["upload_port"]),
        capture=capture,
        proxy_host=config.get("proxy_host"),
        proxy_port=int(config["proxy_port"]) if config.get("proxy_port") else None,
        upstream_dns=str(config.get("upstream_dns") or "1.1.1.1"),
    )
    extra_ports = {
        int(port)
        for port in (config.get("proxy_ports") or EXTRA_PROXY_PORTS)
        if int(port) not in {int(config["mqtt_port"]), int(config["upload_port"])}
    }
    proxy = CloudProxy(
        bind=config["bind"],
        ports=extra_ports,
        upstream_dns=str(config.get("upstream_dns") or "1.1.1.1"),
        proxy_host=config.get("proxy_host"),
        proxy_port=int(config["proxy_port"]) if config.get("proxy_port") else None,
        capture=capture,
    )
    api = ApiServer(config["api_host"], int(config["api_port"]), store, broker.protocol, maps, history)
    uploads = UploadServer(
        config.get("upload_host") or "0.0.0.0",
        int(config["upload_port"]),
        maps,
        capture=capture,
    )
    setup = None
    if config.get("setup_enabled", True):
        setup = SetupServer(
            config.get("setup_host") or "127.0.0.1",
            int(config.get("setup_port") or 8788),
            config,
            store,
            maps,
            capture,
        )
    dns = None
    if config.get("dns_enabled"):
        dns = DnsServer(
            bind=config["bind"],
            port=int(config["dns_port"]),
            advertise_ip=config["advertise_host"],
            upstream=config["upstream_dns"],
            capture=capture,
            steer_local=lambda: broker.listening,
        )

    broker.start()
    proxy.start()
    api.start()
    uploads.start()
    if setup:
        setup.start()
    if dns:
        dns.start()

    stop = False

    def _stop(*_args) -> None:
        nonlocal stop
        stop = True

    signal.signal(signal.SIGINT, _stop)
    signal.signal(signal.SIGTERM, _stop)

    refresh_every = int(config.get("refresh_seconds") or 30)
    last_refresh = 0.0
    logging.getLogger("cloudless_bots").info(
        "cloudless-bots ready advertise_host=%s mqtt=%s api=%s:%s upload=%s setup=%s",
        config["advertise_host"],
        config["mqtt_port"],
        config["api_host"],
        config["api_port"],
        config["upload_port"],
        config.get("setup_port") if setup else "off",
    )
    full_every = max(refresh_every * 4, 120)
    last_full = 0.0
    while not stop:
        now = time.time()
        if local_control(store) and store.snapshot().get("online") and now - last_refresh >= refresh_every:
            try:
                full = now - last_full >= full_every
                broker.protocol.refresh(full=full)
                snapshot = store.snapshot()
                snapshot["map"] = maps.snapshot()
                history.observe(snapshot, snapshot.get("map"))
                if full:
                    last_full = now
                    store.set_map_info(maps.snapshot())
            except Exception as exc:
                logging.getLogger("cloudless_bots").debug("refresh failed: %s", exc)
            last_refresh = now
        time.sleep(1)

    if dns:
        dns.stop()
    if setup:
        setup.stop()
    uploads.stop()
    api.stop()
    broker.stop()
    proxy.stop()
    capture.stop()
    return 0


def _guess_lan_ip() -> str:
    import socket

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(("192.168.1.1", 80))
        return sock.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        sock.close()


if __name__ == "__main__":
    sys.exit(main())
