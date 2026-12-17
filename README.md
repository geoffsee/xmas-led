# xmas-led
<img width="1132" height="1177" alt="image" src="https://github.com/user-attachments/assets/c33cef4a-9c1c-4935-88e7-e33425f3c75b" />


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

Modes live in the `effects/` package (classic, helix, pair, atmosphere, shows) and appear in the web UI mode rail. Highlights:

- **Classic** — solid, candy cane, candy pulse, rainbow, plasma, comets, embers, fire, sparkle, twinkle, snow, chase, theater, meteor, wipe, icicle, breathe, alternate, mirror
- **Helix** — spiral, double ribbon, climb/falling ring, bounce, stacked rings, unfurl, drain, tip lantern, peppermint, candy melt, direction reverse
- **Pair** (side-by-side poles) — twins, counter-rotate, half offset, echo, shared climb/fall, seesaw, color swap, palette lock, braid, mirror wind, joint wipe/breathe/twinkle, marching
- **Atmosphere** — aurora, candle, frost bloom, snow lock, icicle lock, star field, comet/meteor pair, garland sag, color tide, ornament, rainbow helix, plasma pair
- **Shows** — dusk intro, spin-up, climb bloom, palette tour, weather pass, dawn outro

Each port can set its own pixel count and Art-Net universe. **Blackout** also clears unused universes 0–3 so controllers that hold the last frame go dark.

## Arrangement

The page has a timeline with one lane per universe. Drag an effect onto a lane (clips default to 30 seconds), then play, pause, stop, or loop. Clips on the same port cannot overlap. Playback runs inside the Art-Net process, so the show keeps going if you close the browser. `config.example.json` includes a starter arrangement with `playing` set to false.

## Radio

`music/` follows a station from the same process. It does not open a second Art-Net socket. Music on the page decodes a stream (the default is [105.3 The Breeze](https://stream.revma.ihrhls.com/zc4900)) and reads the station’s now-playing title. A matching `.mid` file under `midi/`, or the directory in `XMAS_LED_MIDI`, is stretched to that song’s duration. Melody, bass, kick, and snare are painted on the strips, and section clips still use the arrangement timeline. A title with no score gets a structural template. When the history row is a commercial, a station ident, or has run past its listed duration, the chart pauses and the poles hold a slow candy cane.

The radio panel draws the station clock against the show playhead and prints the heard tempo next to the chart tempo.

## Agent control

`mcp_server.py` is a local stdio MCP server. It calls `GET` and `POST /api/state` on a running `web_ui.py`. The default URL is `http://127.0.0.1:8069`; override it with `XMAS_LED_URL` or `--url`.

```toml
[mcp_servers.xmas-led]
command = "python3"
args = ["mcp_server.py"]

[mcp_servers.xmas-led.env]
XMAS_LED_URL = "http://127.0.0.1:8069"
```

Tools: `get_show_state`, `list_effects`, `set_effect`, `set_port`, `set_stage`, `control_show`, `place_clip`, `remove_clip`, `get_music_state`, `validate_arrangement`, `activate_music_show`, `set_music_mode`, `set_sync_offset`. Setting a mode pauses the arrangement. Changing a port or speed alone leaves it playing.

## Tests

```bash
python3 -m unittest discover -s tests
```

## License

MIT — see [LICENSE](LICENSE).
