# xmas-led
<img width="753" height="1246" alt="image" src="https://github.com/user-attachments/assets/95c88b64-281a-4e4b-a16e-1f9e76ab77ca" />


Drive addressable LED strips over **Art-Net** with a DMXking LeDMX4 PRO, [WLED on an ESP32](#use-wled-on-an-esp32), or both. Use the local web UI and an optional Raspberry Pi dusk→dawn schedule.

Default example layout: two 150-pixel 12V GRB strips on Art-Net universes 0 and 1. Set `target_ip` to the DMXking address for any ports that use it.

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

## Use WLED on an ESP32

Try one strip first. This example leaves Port 1 on the DMXking and sends
Port 2 to WLED over Art-Net. The dashboard still renders both strips together.
Run only one copy of `web_ui.py` on your network, either on the desktop or
through the Pi service.

### Set up the ESP32

1. Follow the [WLED getting started guide](https://kno.wled.ge/basics/getting-started/)
   to install WLED and connect it to your network. Note the ESP32’s IPv4 address.
   The computer running the dashboard must be able to reach it on UDP port 6454.
2. In WLED, open **Config → LED Preferences**. Set the LED type, data GPIO,
   length and color order for the attached strip. The example uses 150 pixels
   and GRB. Test a dim solid color in WLED before starting the stream.
3. Under **Config → Sync Interfaces**, use these [realtime settings](https://kno.wled.ge/features/settings/).

   | WLED setting | Value for Port 2 |
   | --- | --- |
   | Receive UDP realtime | On |
   | Network DMX input | Art-Net |
   | Multicast | Off (unicast) |
   | Start universe | 1, matching Port 2 in the dashboard |
   | DMX start address | 1 |
   | DMX mode | Multi RGB |
   | Force max brightness | Off |
   | Timeout | 2500 ms for this test |

4. Save and [reboot WLED](https://kno.wled.ge/interfaces/e1.31-dmx/). Select a
   solid black color with brightness above zero. WLED resumes its local effect
   when the stream times out, so this gives you a dark fallback.

### Route and test the strip

1. In the dashboard, select **Blackout**. Keep **DMXking IP** and **DMXking
   color order** set for Port 1. Check that Port 2 shows universe 1 and the
   correct pixel count. Each dashboard port supports 1–170 RGB pixels.
2. Expand **Try WLED on a strip**. Leave **Port 1 WLED IP** blank, enter the
   ESP32’s address in **Port 2 WLED IP**, then select **Apply outputs**.
3. Select **Solid**, set Port 2’s **Tint** to green and allow a moment for the fade.
   Check the physical strip. The preview shows what the dashboard sends,
   and Art-Net provides no delivery confirmation. If the strip stays dark,
   check the solar schedule, IP address and universe. If colors are swapped,
   adjust the strip’s color order in WLED. The dashboard sends RGB to WLED.

To switch back, select **Blackout**, clear **Port 2 WLED IP** and select
**Apply outputs**. Dashboard routing changes last until the server restarts.

To keep the route after restart, add `wled_ip` to the existing Port 2 object
in `config.json`. Replace the example IP with the ESP32’s address and keep
your other port settings. Restart the dashboard or Pi service to load it.

```json
{
  "ports": {
    "2": {
      "universe": 1,
      "pixels": 150,
      "wled_ip": "192.168.1.51"
    }
  }
}
```

Remove `wled_ip` from that port to restore the DMXking default on startup.

## Reducing flashes and contrast

The dashboard, its live preview, the offline rehearsal and the standalone Pi
candy-cane daemon use `GentleOutput` in `pi/pixel_output.py`. The controller
averages each pixel over at least 0.6 seconds, blends adjacent pixels, then
eases to the result over the next interval. The RGB ceiling is 80 out of
255 per channel. This is a command limit, not a measured light level.
Blackout clears the output immediately. Restarting or re-enabling output
fades up from black. The station renderer looks ahead one interval to
compensate for smoothing without changing the radio clock.

The controller softens red, removes orange and amber, and prevents red and
blue from appearing together or alternating rapidly on the two poles. The
preview percentage shows the peak channel value. The hardware diagnostics
are separate tools and should stay out of public performances.

The [Epilepsy Foundation](https://www.epilepsy.com/what-is-epilepsy/seizure-triggers/photosensitivity)
identifies flashing lights and contrasting patterns as possible triggers.
Software checks cannot establish safety for an individual, measure physical
brightness or detect driver flicker. Use blackout or steady lighting when
animated lighting is unsuitable. Check the actual installation before public use.

## Effects

Modes live in the `effects/` package (classic, helix, pair, atmosphere, shows) and appear in the web UI mode rail. Highlights:

- **Classic** — solid, candy cane, candy pulse, rainbow, plasma, comets, embers, fire, sparkle, twinkle, snow, chase, theater, meteor, wipe, icicle, breathe, alternate, mirror
- **Helix** — spiral, double ribbon, climb/falling ring, bounce, stacked rings, unfurl, drain, tip lantern, peppermint, candy melt, direction reverse
- **Pair** (side-by-side poles) — twins, counter-rotate, half offset, echo, shared climb/fall, seesaw, color swap, palette lock, braid, mirror wind, joint wipe/breathe/twinkle, marching
- **Atmosphere** — rain stick, aurora, candle, frost bloom, snow lock, icicle lock, star field, comet/meteor pair, garland sag, color tide, ornament, rainbow helix, plasma pair
- **Shows** — dusk intro, spin-up, climb bloom, palette tour, weather pass, dawn outro, light toss, gravity, collision, curtain reveal, spark fountain, freeze and release, grand finale

Each port can set its own pixel count and Art-Net universe. **Blackout** also clears unused universes 0–3 so controllers that hold the last frame go dark.

Select **Atmosphere → Rain stick** (`rainstick`) for a continuous cascade of
mint and white beads. New beads fall from the tips while earlier ones bounce
and fade at the base. The second cane follows slightly behind.

## Porch choreography

Choose **Porch → Porch tour** for all twelve scenes. At speed 1 the tour lasts
96 seconds. The [silent preview](examples/porch-tour.mp4) runs at speed 1 with smoothing. Pick an individual scene to loop it. During radio playback the
director fits each scene to its cue on the song's beat grid.

Each port in the controller JSON can specify `turns` (default 30, negative
for opposite winding), `phase` (starting angle in revolutions, default 0),
and `reverse` (true when pixel zero is at the top). Count the wraps on each
pole and adjust these values independently. Restart the dashboard after
editing the configuration. The preview uses the defaults.

### Rebuild saved shows

Run these commands from the project root. The first previews changes. The second
backs up the affected files and applies the rebuild.

```sh
python3 -m music.regenerate
python3 -m music.regenerate --apply
```

The defaults are `shows/` and `midi/`. Set `XMAS_LED_MIDI` or pass
`--midi PATH` to select a score library. Use `--shows PATH` for a separate
catalog. Generated shows use their saved durations and original MIDI filenames.
The script validates the whole selection before writing. Missing or ambiguous
scores stop the rebuild. It copies changed originals to a sibling
`shows-before-*` directory and replaces each changed JSON file atomically.
The controller picks up a rebuilt show the next time that recording plays.

Unmarked shows are preserved by default. Use `--include-legacy` only to
recompose older MIDI charts without a saved beat grid. This can replace
hand-edited cues.

### Musical analysis and candidate selection

The default rebuild compares 32 deterministic options, including the starting
arrangement with gentler substitutions. To review one title on a copy of a
catalog with its MIDI library available, run

```sh
python3 -m music.regenerate --song "Carol of the Bells" --profile cinematic \
  --candidates 32 --quality-report .cache/carol.json
```

The title filter matches substrings and can select multiple recordings. Add
`--apply` after reviewing the report. Candidate counts range from 1 to 256.
Profiles are cinematic, elegant, playful, traditional, winter and spectacular.
Every profile uses the same output limits.

The compiler looks for recurring four-note interval and rhythm patterns,
rising and falling lines, held notes, percussion fills, changes in density
and explicit MIDI key signature changes. Cues retain their beat boundaries.
Headliners retain their authored ordering with substitutions for repeating
bands and abrupt swaps. First plays get lightweight layers. The background
learner checks four options when saving a new recording.

The report includes the baseline and winning scores, the selected index,
rejections and per-cue features. Scores estimate musical fit (25), story
and motif recall (20), pole interaction (15), variety (10), coverage (10),
transitions (10) and dynamics (10). The search reuses sampled effect motion
from two 36-pixel poles at 16 points per effect. Scores are heuristics,
not safety ratings. The separate output limits also apply to old charts.

### Optional headliner shows

Compile the [22 timed cue sheets](examples/headliners.txt) into a **new**
directory. A second entry covers the alternate spelling of José Feliciano.

```sh
python3 -m music.headliners .cache/headliners
python3 -m music.regenerate --shows .cache/headliners
```

Copy selected JSON files into `shows/` to use them. Check for existing
arrangements with the same filenames before copying. These shows can use
the timing in the sheet when no matching MIDI is available. Regeneration
retains the original choice of MIDI or sheet timing.

## Paired station shows

Automatic shows give both poles the same movement and beat grid. Light Toss
hands a highlight across the tips. Gravity alternates the arcs in verses and
launches them together in choruses. A short fade links phrases, and the
final burst fits inside its cue even on a shorter radio edit.

The station and rotation learner use MIDI tempo changes and note density
when available. Without a matching score the station uses a timed template.
Saved choreography keeps its chosen effects and note routing. Manual mode
still lets you run independent effects on each port.

### Rehearse without a controller

Run a one-minute demo from the repository root.

```bash
python3 -m music.rehearse
```

Open `.cache/rehearsal.html` in a browser. The left pair shows the original
arrangement and the right pair shows station playback. Click a section to
jump to it, or choose **Load local audio** to follow a recording on your
device. The generated page contains rendered frames and song labels. It
works offline and leaves audio files on your device.

Use `--song` with an artist, title and duration in seconds (45–600).
Repeat it to add more tracks to the selector. Lower `--fps` to reduce file size.

```bash
python3 -m music.rehearse --song "Demo" "First Snow" 150 --fps 12
```

## Arrangement

The page has a timeline with one lane per universe. Drag an effect onto a lane (clips default to 30 seconds), then play, pause, stop, or loop. Clips on the same port cannot overlap. Playback runs inside the Art-Net process, so the show keeps going if you close the browser. `config.example.json` includes a starter arrangement with `playing` set to false.

## Radio

The [radio synchronization guide](radio_sync/README.md) covers station profiles,
manual offsets, USB line input, RTL-SDR, SoapySDR and remote timing over HTTPS.
The default follows the internet stream. Configure the `radio` block in
`config.json` to follow a different station or the local FM broadcast.

With a dedicated RTL-SDR, select **Listen live** beside the station name to
hear the same receiver used for calibration. See [live listening and HD Radio](radio_sync/README.md#listen-live)
for HD1 preference, analog fallback and continuous calibration.

Christmas scores ship in [`Christmas-MIDI.tar.zst`](Christmas-MIDI.tar.zst): 527 Standard MIDI files and a `_manifest.json` index. Unpack them into `midi/` next to `web_ui.py`. That folder is the library. Set `XMAS_LED_MIDI` to use a different directory. Decoding the stream needs `ffmpeg` on `PATH`, or the `imageio-ffmpeg` package.

```bash
mkdir -p midi
zstd -dc Christmas-MIDI.tar.zst | tar -x -C midi --strip-components=1
```

`music/` follows a station from the same process and does not open a second Art-Net socket. Press **Music**. The stream field is already [105.3 The Breeze](https://stream.revma.ihrhls.com/zc4900). The page reads the station’s now-playing title, matches a filename in the library, and stretches that score to the song’s length. Melody, bass, kick, and snare are painted on the strips. Section clips still use the arrangement timeline. A title with no score gets a structural template. A commercial, a station ident, or a song that runs past its listed duration pauses the chart and holds a slow candy cane. A `.mid` file added to the library is picked up on the next song.

For the default Breeze URL, the controller opens a second audio connection to read song changes embedded in the stream (ICY metadata). Each new song starts the show clock immediately. Every two seconds, the controller checks for drift and adjusts the show by up to 0.35 seconds. **Apply offset** shifts the lights in seconds. Use a negative value if the lights change first and a positive value if the music changes first.

When joining mid-song or missing stream tags, the controller uses station history as a fallback. It subtracts an estimated 31 seconds from the station time based on a measured delay for this stream. If the first tag has no matching history entry, the show starts at zero. The next song change supplies a fresh timing reference. Buffering in your listening app can still affect synchronization.

**Reactive** follows loudness. **Ambient** is the quiet fallback. **Choreographed** plays the loaded chart. **Off** returns the poles to the palette. The strip under the level meter is the station clock against the show playhead, and it prints the heard tempo next to the chart tempo.

## Agent control

`mcp_server.py` is a local stdio MCP server. It calls `GET` and `POST /api/state` on a running `web_ui.py`. The default URL is `http://127.0.0.1:8069`; override it with `XMAS_LED_URL` or `--url`.

```toml
[mcp_servers.xmas-led]
command = "python3"
args = ["mcp_server.py"]

[mcp_servers.xmas-led.env]
XMAS_LED_URL = "http://127.0.0.1:8069"
```

Tools: `get_show_state`, `list_effects`, `set_effect`, `set_port`, `set_stage`, `control_show`, `place_clip`, `remove_clip`, `get_music_state`, `validate_arrangement`, `activate_music_show`, `set_music_mode`, `set_sync_offset`, `inspect_midi`, `save_choreography`. Setting a mode pauses the arrangement. Changing a port or speed alone leaves it playing.

## Author a radio show through MCP

The controller reads MIDI files from `midi/` or `XMAS_LED_MIDI` and keeps compiled shows in `shows/` next to `web_ui.py`. Point the stdio server `mcp_server.py` at the controller with `--url` or `XMAS_LED_URL`. Both tools operate on the controller's files. The controller's HTTP API allows writes, so keep it on a trusted network.

1. Read `get_music_state` for the broadcast artist and title. Call `inspect_midi` with those exact fields and, if known, the recording's `duration` in seconds. Check the matched filename, estimated sections, beat times, instrument counts and any saved cues. A MIDI arrangement can differ from the recording.
2. Pick effects with `list_effects`. Write cues like [the Jackson 5 example](examples/jackson-5.json). Start at beat 0, use increasing zero-based beat indices and leave at least a second per cue. Each cue lasts until the next cue or the end. Left and right correspond to ports 1 and 2. Optional colors are six-digit hex values for effects that use a tint.
3. Use `split` to put melody on the left and rhythm on the right, `swap` to reverse them, `answer` to alternate every four beats, `together` for both, or `quiet` for the background alone. Add a gold `sweep` for movement every four beats from the cue.
4. Set `at` on any cue to place that beat at a specific recording second. Notes between neighboring cues stretch to fit. Cues without `at` keep their original grid times. Use the same duration when inspecting and saving.
5. Send the example's fields plus `preview: true` to `save_choreography` for a dry run. Review the timings, then repeat with `preview: false` to save. Revisions require `replace: true`. Neither action interrupts playback.

In automatic station mode the next matching artist and title load the saved show before the generic MIDI or template fallback. Case, spacing and punctuation are ignored. Different edits by the same artist with identical titles share a show. The player scales saved cue times for listed durations within 20% when the clips remain long enough. Larger differences use the normal fallback. The controller can replay the saved notes without MCP or the original MIDI file.

This branch includes the compiled Jackson 5 show in `shows/`. Use `preview: true` when trying the example without replacing it.

The [offline rehearsal](examples/jackson-5-preview.html) contains the rendered lights for the sample show at 20 frames per second. Load your own recording in the browser to check timing. The example uses the 142-second stream duration and estimated MIDI timing.

## Live radio and the song library

After unpacking the MIDI library, run `python3 -m music.install_rotation` to compile the [14 additional cue sheets](examples/rotation.json). The installer preserves existing shows. Each cue can set a lighting `role` (intro, verse, build, chorus, break, phrase, finale or outro) and a `motion` (relay, mirror, bells, nose, bounce, march or off). Roles control brightness and crescendos. A new song fades in over 1.25 seconds. Blackout skips the fade.

The dashboard previews the frames sent to each port. **Live beat** means recent audio attacks agree on a pulse. **Score timing** uses the chart when the signal is unclear. For similar tempos, the renderer gradually shifts timing by up to 120 milliseconds. A different arrangement or buffered player can still sound out of sync. **Follow radio** rejoins the station after manual control.

Set these environment variables on the controller as needed.

- `XMAS_LED_AUTOSTART=1` starts the station whenever the controller process starts, including after a reboot. The solar schedule still gates output. Manual holds and blackout last until explicitly released or the service restarts.
- `XMAS_LED_LEARN=1` enables a local rule-based composer. On song changes and roughly once a minute it checks for missing choreography, uses MIDI density and the beat grid to assign cues, and saves a show for a future play. It leaves existing shows alone. Missing scores stay flagged for review. No remote model or API key is needed.

The default Breeze stream logs play metadata in `rotation.sqlite3` alongside the controller. This local database contains song IDs, duration, MIDI matches, show status and detected tempo when available. **Recent songs** shows the latest 12 plays. The MCP tool `review_rotation` returns up to 100 for an agent to review. Use `inspect_midi` and preview any revisions before deliberately replacing a generated show. No audio is stored.

## Development checks

Run the tests with Python 3.10 or newer.

```bash
python3 -m unittest discover -s tests
```

Use Ruff for Python linting and formatting and ShellCheck for the Pi installer. These tools are optional for running the lights.

```bash
uvx ruff check .
uvx ruff format --check .
shellcheck pi/install.sh
```

Run `uvx ruff format .` to apply the formatting rules in `ruff.toml`.

## License

MIT — see [LICENSE](LICENSE).
