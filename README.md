# xmas-led
<img width="985" height="1004" alt="image" src="https://github.com/user-attachments/assets/90ea0ce7-bded-4c11-b0b8-7eb1135505a8" />

Drive addressable LED strips over **Art-Net** (e.g. DMXking LeDMX4 PRO) with a local web UI and an optional Raspberry Pi dusk→dawn schedule.

Default example layout: two 150-pixel 12V GRB strips on Art-Net universes 0 and 1. Set `target_ip` to your controller.

## Mac / desktop UI

```bash
cp config.example.json config.json   # edit target_ip + location
python3 web_ui.py
# http://127.0.0.1:8069
```

## Raspberry Pi (boot + solar schedule)

See **[pi/README.md](pi/README.md)** for:

- Imaging / first boot (SSH, Wi‑Fi SSID of your choosing)
- systemd service that starts on boot
- dusk→dawn schedule from sunrise/sunset

## Effects

Modes in the web UI include solid, candy cane, candy pulse, rainbow, plasma, comets, embers, fire, sparkle, twinkle, snow, chase, theater, meteor, wipe, icicle, breathe, alternate, and mirror. Each port can set its own pixel count and Art-Net universe. **Blackout** also clears unused universes 0–3 so controllers that hold the last frame go dark.

## License

MIT — see [LICENSE](LICENSE).
