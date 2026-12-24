#!/usr/bin/env bash
# Gives the dev guide its own address on this box's panel, for Discord to open.
#   bash deploy/dev_guide.sh [domain]      (default guide.oybgaming.com)
# Point the domain at this box first. The main website isn't touched.
set -euo pipefail
DOMAIN="${1:-guide.oybgaming.com}"
REPO_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
[ "$(id -u)" -eq 0 ] || { echo "Run this as root."; exit 1; }

python3 - "$REPO_DIR/panel.local.json" "$DOMAIN" <<'PY'
import json, sys
path, domain = sys.argv[1], sys.argv[2]
config = json.load(open(path))
config["guide_host"] = domain
json.dump(config, open(path, "w"), indent=2)
PY
if grep -qE "^$DOMAIN[ ,{]" /etc/caddy/Caddyfile; then
    echo "Caddy already serves $DOMAIN"
else
    PORT="$(python3 -c "import json; print(json.load(open('$REPO_DIR/panel.local.json')).get('port', 8090))")"
    printf '\n%s {\n\treverse_proxy 127.0.0.1:%s\n}\n' "$DOMAIN" "$PORT" >> /etc/caddy/Caddyfile
fi
systemctl restart oyb-panel caddy
echo "Done. In the bot's Activities settings, map / to $DOMAIN"
