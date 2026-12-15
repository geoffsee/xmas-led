# xmas-led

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

## License

MIT — see [LICENSE](LICENSE).
