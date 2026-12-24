# Radio synchronization

Start with the `radio` block in [config.example.json](../config.example.json).
Restart `web_ui.py` after editing the file. Existing installations without a
radio block keep their default stream. The default and manual clocks require
only the Python standard library. The existing music follower uses FFmpeg.

## Choose a station

For a station that sends standard ICY titles, add this top-level configuration.
Replace the example URL with a direct continuous audio stream.

```json
{
  "radio": {
    "name": "Example FM",
    "id": "example-fm",
    "stream_url": "https://example.org/live.mp3",
    "frequency_mhz": 99.9,
    "metadata": {"provider": "icy"},
    "sync": {"provider": "manual", "offset_seconds": 12}
  }
}
```

A positive manual value advances the show from the stream position. The
existing **Apply offset** control adds fine adjustment separately. Set both
to zero before measuring a fixed offset. Use **Follow radio** to select the
configured station. Pasting another stream into the player leaves the station
profile inactive to prevent matching unrelated metadata.

| Metadata provider | What supplies the clock |
| --- | --- |
| `icy` | A change in the embedded artist and title. The first tag on a new connection may be mid-song. Measured lag is applied from the next observed transition. |
| `iheart` | Set `station_id` to the numeric stream ID. The calibrated history clock requires an ADTS AAC stream with iHeart ICY tags and matching track IDs. |
| `json` | Set `url` to a JSON document with `title`, optional `artist`, `track_id`, `duration`, and either `elapsed` or `started_at` in Unix seconds. Use seconds for durations and positions. |

For nested JSON, a metadata block can look like this.

```json
{
  "provider": "json",
  "url": "https://example.org/playing.json",
  "fields": {
    "title": "song.name",
    "artist": "song.artist",
    "started_at": "song.start",
    "duration": "song.seconds"
  }
}
```

JSON elapsed time is assumed to describe the stream. If the metadata leads
the stream, set `metadata.stream_delay_seconds` to that lead. For an already
accurate broadcast clock, use the uncorrected JSON position with stream mode.
A measured web delay and a correction to station history are different values.
The player applies the history correction directly when available.

## Choose one sync provider

Replace the `sync` block with one of the following examples. Receiver drivers
are optional. Install them in the Python environment that runs the web UI.

| Provider | Example sync block |
| --- | --- |
| Internet | `{"provider":"stream"}` |
| Fixed adjustment | `{"provider":"manual","offset_seconds":12}` |
| USB audio | `{"provider":"audio_input","device":"default"}` |
| RTL-SDR | `{"provider":"rtl_sdr","gain_db":30}` |
| SoapySDR | `{"provider":"soapy_sdr","device":{"driver":"bladerf"},"channel":0,"gain_db":35}` |
| Remote | `{"provider":"remote","url":"https://example.org/v1/timing"}` |

Local calibration needs NumPy, SciPy and `ffmpeg` on PATH. For a radio's
line output connected to a computer input, tune the radio first and install
`sounddevice` and PortAudio. For either SDR option install the SoapySDR Python
bindings and the hardware driver, including the RTL-SDR module for `rtl_sdr`.
The tuner must support 2 MS/s and the chosen FM frequency. Channels start at
zero. Set a gain supported by the device. The code opens only a receive stream.
Use a dedicated available device or arrange access through a remote service.

```bash
python3 -m radio_sync discover
python3 -m radio_sync test --config config.json
python3 -m radio_sync calibrate --config config.json
```

Discovery lists local sound input indexes and SoapySDR device selectors.
The test opens the configured input for three seconds and reports levels.
The standalone calibrate command prints a result for diagnostics. The UI
manages its own cache. Avoid running two captures against the same device.

## Listen live

For a dedicated RTL-SDR, replace `radio.sync` with this example. Set
`radio.frequency_mhz` to your station and choose a gain for your antenna.

```json
{
  "provider": "rtl_sdr",
  "gain_db": 10,
  "prefer_hd": true,
  "narrow": true,
  "calibrate_on_start": true,
  "periodic": true,
  "interval_minutes": 1
}
```

On Debian or Raspberry Pi OS, install the analog receiver and player dependencies
in the same environment that runs the dashboard.

```bash
sudo apt-get update
sudo apt-get install python3-numpy python3-scipy python3-soapysdr soapysdr-module-rtlsdr ffmpeg
python3 -m radio_sync discover
```

Check that the service account can open the receiver. With multiple dongles,
set `sync.device` to the discovered selector including its serial string.
For HD1, install [nrsc5](https://github.com/theori-io/nrsc5#building-on-ubuntu-debian-or-raspbian)
with audio decoding enabled and put the executable on the service PATH.
Set `prefer_hd` to false to skip the decoder and use analog FM immediately.
The optional `narrow` setting filters the analog channel to ±40 kHz and
checks ambiguous spectral matches against the audio waveform. Try it for
weak reception. Both options default to false.

When following FM, the controller ignores songs tagged as web-only filler
by iHeart. It uses calibrated station history when available and otherwise
shows a station break. Stream-only playback still follows those songs.

**Experimental RDS song identification** depends on reception and the
station transmitting usable artist and title data. To enable it on analog FM, install
[redsea](https://github.com/windytan/redsea) on the service PATH and set
`radio.sync.rds` to `true`. The controller keeps one shared receiver open
while following the station. It reads RadioText before audio filtering,
including when narrow mode is enabled. Two matching RT+ artist/title pairs
or repeated “Now playing: Title by Artist” announcements confirm a song.
The dashboard labels these titles **FM RDS**. The first observation gives
an estimated start until matching station timing arrives. After 15 seconds
without a matching announcement the normal metadata sources take over.
HD1 uses the station metadata fallback. RDS is disabled by default.

Restart the dashboard and select **Listen live** beside the station name.
The volume slider affects your browser only. **Stop listening** releases
your player while other listeners and calibration continue. The live
`/api/radio/live.mp3` endpoint requires FFmpeg with libmp3lame and supports
four concurrent listeners. Anyone who can reach the dashboard can tune in,
so keep it on a trusted network. Browser buffering adds some playback delay.
Use an over-the-air receiver to judge alignment.

With `prefer_hd` enabled, allow up to 12 seconds to acquire HD1. The dashboard
shows which broadcast is playing. If decoding fails or audio drops out,
listening and calibration switch to analog FM. A new receiver session can
retry HD1 after ten minutes. An active analog session stays uninterrupted.
A change of broadcast invalidates the previous timing and cancels any
measurement that spans both sources.

**Continuous calibration** uses a one-minute minimum between starts. Each
comparison takes longer than a minute, so the next one starts as soon as
the current one finishes. Short failures wait for the remainder of that
minute. Listening works even when scheduled output is off.

## Run a show

Open **Radio synchronization** in the radio panel. **Find inputs** scans
local devices. **Test receiver** checks levels. **Calibrate now** compares
24 seconds of receiver audio against the stream. A remote receiver offers
a connection test and either a refresh or a calibration request. The control
panel reports the applied clock, lag, correlation, agreeing sections when
available and measurement age. The checkboxes last until restart. Set
`calibrate_on_start`, `periodic` and `interval_minutes` in the sync block
for persistent defaults. Automatic calibration runs while autonomous station
playback and scheduled light output are active. Manual requests can run
outside that window. Disable receiver timing to use the stream immediately.

The default interval is 45 minutes. Results expire within one hour. The
worker retains a valid sample across temporary failures and falls back to
stream timing on expiry. The audio comparison rejects weak or ambiguous
matches and requires agreement in at least two of three sections. An iHeart
measurement can wait up to eight minutes for a usable song change. FM and
web ads may differ, and late metadata can leave the opening of a song
unidentified. The stream's instantaneous beats are ignored during FM timing.

## Remote timing protocol

Keep the station ID and frequency identical on both ends and synchronize
their system clocks. The client polls an HTTPS URL every 30 seconds while
active. Supply `ca` for a private CA, and `cert` and `key` together for mutual
TLS. Values are local file paths. Keep keys outside the checkout. The client
does not follow redirects. GET returns a JSON object like this with a fresh
`measured_at` Unix timestamp, or an empty object while waiting.

```json
{
  "station": "example-fm",
  "frequency_mhz": 99.9,
  "measured_at": 1797643457,
  "stream_delay_seconds": 20.33,
  "fm_clock_offset_seconds": -10.54,
  "confidence": 0.536,
  "sections": 3,
  "valid_for_seconds": 3600
}
```

Omit the signed history correction for a stream-only measurement. The
optional `sections` field counts agreeing sections. Only timing values are
accepted. No audio or device controls travel in the document. With
`"trigger":true`, calibration requests send an empty POST to the same URL.
Return 200 or 202 with the current document or an empty object. The remote
operator controls device ownership, authentication, and request limits.
Use the dashboard on a trusted network. Its controls can request captures.

## Optional Raspberry Pi USB watchdog

For a dedicated Pi 4 with a local RTL2838 receiver, see the [USB recovery guide](watchdog/README.md). Installation is separate and opt-in.
