#!/command/with-contenv bashio
set -euo pipefail
cd /opt/cloudless-bots
exec python3 -m cloudless_bots.app_runtime
