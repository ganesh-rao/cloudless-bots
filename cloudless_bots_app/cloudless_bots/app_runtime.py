"""Start Cloudless Bots as a Home Assistant App."""

from __future__ import annotations

import json
import logging
import os
import socket
from pathlib import Path
from typing import Any
from urllib.request import Request, urlopen

from .ha_install import install_integration
from .server import _guess_lan_ip, main
from .setup import port_in_use

ROOT = Path(__file__).resolve().parent.parent
OPTIONS_PATH = Path("/data/options.json")
CONFIG_PATH = Path("/data/config.json")


def run() -> int:
    logging.basicConfig(
        level=os.environ.get("CLOUDLESS_BOTS_LOG", "INFO"),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    options = _load_options()
    advertise = str(options.get("advertise_host") or "").strip() or _guess_lan_ip()
    dns_enabled = bool(options.get("dns_enabled", True))
    dns_note = ""
    if dns_enabled and port_in_use(53, udp=True):
        dns_enabled = False
        dns_note = (
            "Port 53 is already in use, usually by AdGuard or Pi-hole. "
            f"Add a DNS rewrite for *.iot.dreame.tech to {advertise}."
        )
        logging.getLogger("cloudless_bots").warning(dns_note)

    install = install_integration()
    logging.getLogger("cloudless_bots").info("integration install: %s", install)

    ingress_port = _ingress_port()
    config = {
        "advertise_host": advertise,
        "bind": "0.0.0.0",
        "mqtt_port": 19973,
        "api_host": "127.0.0.1",
        "api_port": 8787,
        "dns_enabled": dns_enabled,
        "dns_port": 53,
        "dns_note": dns_note,
        "upstream_dns": str(options.get("upstream_dns") or "").strip() or _guess_upstream_dns(),
        "certfile": str(ROOT / "certs" / "server_chain.pem"),
        "keyfile": str(ROOT / "certs" / "server.key"),
        "refresh_seconds": 30,
        "upload_host": "0.0.0.0",
        "upload_port": 19980,
        "data_dir": "/data",
        "setup_enabled": True,
        "setup_host": "0.0.0.0",
        "setup_port": ingress_port,
    }
    CONFIG_PATH.write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")
    return main(["--config", str(CONFIG_PATH)])


def _load_options() -> dict[str, Any]:
    if OPTIONS_PATH.is_file():
        return json.loads(OPTIONS_PATH.read_text(encoding="utf-8"))
    return {}


def _ingress_port() -> int:
    token = os.environ.get("SUPERVISOR_TOKEN")
    if not token:
        return 8099
    req = Request(
        "http://supervisor/addons/self/info",
        headers={"Authorization": f"Bearer {token}"},
    )
    with urlopen(req, timeout=10) as response:
        payload = json.loads(response.read().decode("utf-8"))
    data = payload.get("data") if isinstance(payload, dict) else None
    port = (data or payload or {}).get("ingress_port")
    if not port:
        raise RuntimeError("Supervisor did not provide an ingress port")
    return int(port)


def _guess_upstream_dns() -> str:
    resolv = Path("/etc/resolv.conf")
    if resolv.is_file():
        for line in resolv.read_text(encoding="utf-8").splitlines():
            parts = line.split()
            if len(parts) >= 2 and parts[0] == "nameserver" and not parts[1].startswith("127."):
                return parts[1]
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(("192.168.1.1", 80))
        return "192.168.1.1"
    except OSError:
        return "1.1.1.1"
    finally:
        sock.close()


if __name__ == "__main__":
    raise SystemExit(run())
