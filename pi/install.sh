#!/usr/bin/env bash
# Run on the Raspberry Pi after first boot (as pi).
set -euo pipefail

# Prefer clone root /home/pi/xmas-led; fall back to parent of this pi/ dir.
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
if [[ -f /home/pi/xmas-led/web_ui.py ]]; then
  PI_DIR=/home/pi/xmas-led
elif [[ -f "$SCRIPT_DIR/../web_ui.py" ]]; then
  PI_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
else
  PI_DIR="$SCRIPT_DIR"
fi
SERVICE_SRC="$SCRIPT_DIR/xmas-led.service"
SERVICE_DST=/etc/systemd/system/xmas-led.service

echo "==> Installing xmas-led from $PI_DIR"

if [[ ! -f "$PI_DIR/config.json" ]]; then
  if [[ -f "$PI_DIR/config.example.json" ]]; then
    echo "Missing $PI_DIR/config.json — copy config.example.json and set target_ip." >&2
  else
    echo "Missing $PI_DIR/config.json" >&2
  fi
  exit 1
fi

echo "==> Edit location before enabling if needed:"
python3 - <<PY
import json
from pathlib import Path
c=json.loads(Path("$PI_DIR/config.json").read_text())
loc=c["location"]
print(f"    lat={loc['latitude']} lon={loc['longitude']} tz={loc['timezone']}")
print(f"    target={c['target_ip']}  mode={c.get('mode')}")
PY

chmod +x "$PI_DIR/xmas_led_daemon.py"

echo "==> Installing systemd unit"
sudo cp "$SERVICE_SRC" "$SERVICE_DST"
sudo systemctl daemon-reload
sudo systemctl enable xmas-led.service
sudo systemctl restart xmas-led.service
sudo systemctl --no-pager --full status xmas-led.service || true

echo
echo "Done. Logs: journalctl -u xmas-led -f"
echo "Force on (test): sudo systemctl stop xmas-led && python3 $PI_DIR/xmas_led_daemon.py --force-on"
echo "Remember: set latitude/longitude in $PI_DIR/config.json to your site."
