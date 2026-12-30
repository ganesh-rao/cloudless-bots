#!/usr/bin/env bash
set -euo pipefail

# Install cloudless-bots on the Home Assistant thin client.
# Run from the cloudless-bots directory:
#   sudo ./deploy/install.sh

SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DEST="${DEST:-/opt/cloudless-bots}"
HA_CONFIG="${HA_CONFIG:-}"

if [[ $EUID -ne 0 ]]; then
  echo "Run as root: sudo ./deploy/install.sh" >&2
  exit 1
fi

if [[ ! -f "$SRC/certs/server_chain.pem" || ! -f "$SRC/certs/server.key" ]]; then
  echo "Missing certs in $SRC/certs" >&2
  exit 1
fi

mkdir -p "$DEST"
cp -a "$SRC/cloudless_bots" "$SRC/certs" "$DEST/"
if [[ -f "$DEST/config.json" ]]; then
  echo "Keeping existing $DEST/config.json"
else
  ADVERTISE_HOST="${ADVERTISE_HOST:-$(hostname -I | awk '{print $1}')}"
  cat > "$DEST/config.json" <<EOF
{
  "advertise_host": "$ADVERTISE_HOST",
  "bind": "0.0.0.0",
  "mqtt_port": 19973,
  "api_host": "127.0.0.1",
  "api_port": 8787,
  "dns_enabled": true,
  "dns_port": 53,
  "upstream_dns": "192.168.1.1",
  "certfile": "certs/server_chain.pem",
  "keyfile": "certs/server.key",
  "refresh_seconds": 30,
  "upload_host": "0.0.0.0",
  "upload_port": 19980,
  "data_dir": "data",
  "setup_enabled": true,
  "setup_host": "127.0.0.1",
  "setup_port": 8788
}
EOF
fi
chmod 600 "$DEST/certs/server.key"

install -m 644 "$SRC/deploy/cloudless-bots.service" /etc/systemd/system/cloudless-bots.service
systemctl daemon-reload
systemctl enable --now cloudless-bots.service

if [[ -z "$HA_CONFIG" ]]; then
  for candidate in /config /usr/share/hassio/homeassistant /home/homeassistant/.homeassistant "$HOME/.homeassistant"; do
    if [[ -d "$candidate" ]]; then
      HA_CONFIG="$candidate"
      break
    fi
  done
fi

if [[ -n "$HA_CONFIG" && -d "$HA_CONFIG" ]]; then
  mkdir -p "$HA_CONFIG/custom_components"
  rm -rf "$HA_CONFIG/custom_components/cloudless_bots"
  cp -a "$SRC/custom_components/cloudless_bots" "$HA_CONFIG/custom_components/"
  echo "Installed Home Assistant integration into $HA_CONFIG/custom_components/cloudless_bots"
else
  echo "Home Assistant config directory not found. Copy custom_components/cloudless_bots into your HA config later."
fi

echo
echo "cloudless-bots installed."
echo "  MQTT : 19973"
echo "  API  : 8787"
echo "  Upload: 19980"
echo "  DNS  : 53"
echo "Point the robot DNS at this machine, then add the Cloudless Bots integration in Home Assistant."
