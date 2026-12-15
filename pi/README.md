# Raspberry Pi — xmas-led

Art-Net candy-cane driver for a pixel controller (e.g. LeDMX4 PRO). Starts on boot. Lights run from **dusk to dawn** using local sunrise/sunset.

## 1. Flash + first-boot

Use Raspberry Pi Imager (or cloud-init on `bootfs`) to set:

- hostname (e.g. `xmas-led`)
- user `pi` + a strong password
- SSH enabled
- your Wi‑Fi SSID / password and timezone

Eject the card, boot the Pi on your LAN, wait for first-boot networking, then:

```bash
ssh pi@xmas-led.local
# or: ssh pi@<pi-ip>
```

> Change the password after first login if this Pi is reachable beyond your LAN.

## 2. Copy this repo onto the Pi

From your laptop (with the Pi on the network):

```bash
rsync -av --exclude '.git' --exclude '__pycache__' \
  ./ \
  pi@xmas-led.local:~/xmas-led/
```

Or clone from git if you push the repo.

On the Pi:

```bash
cd ~/xmas-led
cp config.example.json config.json
# edit target_ip + location
```

## 3. Set your location (solar schedule)

Edit `config.json` on the Pi:

```json
"location": {
  "latitude": 40.7128,
  "longitude": -74.0060,
  "timezone": "America/New_York"
}
```

Use your real lat/lon (phone maps drop-pin works). Wrong coords = wrong dusk/dawn.

Schedule defaults:

- **ON** at sunset − 20 minutes  
- **OFF** at sunrise + 20 minutes  

Adjust `schedule.on_offset_minutes` / `off_offset_minutes` as you like.

Also set `target_ip` to your Art-Net controller’s address on the Pi↔controller network. See [NETWORK.md](NETWORK.md).

## 4. Install boot service

```bash
cd ~/xmas-led/pi
chmod +x install.sh
./install.sh
```

That enables `xmas-led.service` so the daemon starts whenever the Pi boots.

```bash
journalctl -u xmas-led -f          # live logs
sudo systemctl status xmas-led
```

## 5. Test without waiting for sunset

```bash
sudo systemctl stop xmas-led
python3 ~/xmas-led/web_ui.py --config ~/xmas-led/config.json --force-on
# Ctrl+C when done, then:
sudo systemctl start xmas-led
```

(Or use `pi/xmas_led_daemon.py --force-on` for the headless daemon.)

## Behaviour

- Speaks Art-Net to `target_ip` from config (Port 1 = universe 0, Port 2 = universe 1, 150 GRB px by default).
- Effect: smooth candy cane (same look as the desktop UI).
- Daytime: sends black so the controller doesn’t hold the last night frame.
- Stdlib only (no pip packages).

## Conflict warning

Don’t run the desktop `web_ui.py` streamer at the same time as the Pi service — two Art-Net sources will fight. Stop the laptop UI (or pause streaming) when the Pi owns the show.
