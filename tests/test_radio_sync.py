"""The default path works without NumPy, SciPy, audio drivers or an SDR."""

import importlib.util
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from radio_sync.clock import position, verified
from radio_sync.profile import Profile
from radio_sync.remote import fetch
from radio_sync.scheduler import Scheduler
from radio_sync.station import current, parse_icy, parse_json

BASE = {
    "name": "Test Radio",
    "id": "T1",
    "stream_url": "https://example.org/audio",
    "frequency_mhz": 99.9,
}
SAMPLE = {
    "station": "T1",
    "frequency_mhz": 99.9,
    "confidence": 0.54,
    "measured_at": 100,
    "stream_delay_seconds": 23,
    "valid_for_seconds": 3600,
    "sections": 3,
}
TRACK = {"artist": "Band", "title": "Song", "track_id": "1", "elapsed": 8, "duration": 180}


def profile(provider="stream", **settings):
    return Profile.read(dict(BASE, sync=dict(settings, provider=provider)))


class StationTests(unittest.TestCase):
    def test_icy_title_and_transition(self):
        p = profile()
        live = parse_icy(b"StreamTitle='Band - Song';StreamUrl='';")
        self.assertEqual((live["artist"], live["title"]), ("Band", "Song"))
        live.update(elapsed=8)
        self.assertEqual(position(p, None, live, SAMPLE), (live, None))
        live["observed_transition"] = True
        self.assertEqual(position(p, None, live, SAMPLE)[0]["elapsed"], 31)
        self.assertIsNone(current(p))

    def test_json_and_manual(self):
        fields = {"artist": "data.band", "title": "data.song", "started_at": "start"}
        p = Profile.read(
            dict(
                BASE,
                metadata={"provider": "json", "url": "https://example.org/title", "fields": fields},
            )
        )
        row = parse_json({"data": {"band": "Band", "song": "Song"}, "start": 92}, fields, 100)
        self.assertEqual(row["elapsed"], 8)
        self.assertEqual(position(p, row, None, SAMPLE)[0]["elapsed"], 31)
        self.assertEqual(
            position(p, row, None, dict(SAMPLE, fm_clock_offset_seconds=-3))[0]["elapsed"], 5
        )
        manual = Scheduler(profile("manual", offset_seconds=4))
        self.assertEqual(position(p, row, None, manual.sample(100))[0]["elapsed"], 12)
        with self.assertRaises(ValueError):
            parse_json({"title": "bad", "elapsed": float("nan")}, {}, 100)

    def test_iheart_custom_station(self):
        p = Profile.read(
            dict(BASE, metadata={"provider": "iheart", "station_id": 42, "stream_delay_seconds": 5})
        )
        with patch("radio_sync.station.fetch_current", return_value=TRACK) as lookup:
            self.assertEqual(current(p), TRACK)
            self.assertIn("/42/trackHistory", lookup.call_args.args[0])
        self.assertEqual(position(p, TRACK, None, None)[0]["elapsed"], 3)

    def test_limits_and_privacy(self):
        for options in (
            {"provider": "other"},
            {"provider": "manual", "offset_seconds": float("nan")},
            {"provider": "remote", "url": "http://example.org"},
            {"provider": "audio_input", "interval_minutes": 0},
            {"provider": "rtl_sdr", "channel": -1},
        ):
            with self.assertRaises(ValueError):
                Profile.read(dict(BASE, sync=options))
        for bad in (
            {"station": "T2"},
            {"frequency_mhz": 90},
            {"sections": 1},
            {"confidence": float("inf")},
        ):
            self.assertIsNone(verified(SAMPLE | bad, 101, profile()))
        self.assertEqual(verified(SAMPLE | {"other": "private"}, 101, profile()), SAMPLE)


class SchedulerTests(unittest.TestCase):
    def setUp(self):
        self.worker = Scheduler(
            profile(
                "remote",
                url="https://example.org/timing",
                cert="hidden",
                key="hidden",
                trigger=True,
            )
        )

    def test_schedule_and_hold(self):
        w = self.worker
        self.assertIsNone(w.task(False, 0))
        self.assertEqual(w.task(True, 10), "auto")
        self.assertIsNone(w.task(True, 11))
        w.busy = False
        self.assertEqual(w.task(True, 40), "poll")
        w.busy = False
        self.assertEqual(w.task(True, 2710), "auto")
        self.assertNotIn("hidden", str(w.public()))
        self.assertNotIn("timing", str(w.public()))

    def test_error_keeps_good_sample_until_expiry(self):
        w = self.worker
        with (
            patch("radio_sync.scheduler.fetch", return_value=SAMPLE) as call,
            patch("time.time", return_value=102),
        ):
            self.assertTrue(w.run_once(True))
            self.assertTrue(call.call_args.kwargs["force"])
        w.next_poll = 0
        with patch("radio_sync.scheduler.fetch", side_effect=OSError("private")):
            self.assertFalse(w.run_once(True))
        self.assertNotIn("private", w.status)
        self.assertEqual(w.sample(3599), SAMPLE)
        self.assertIsNone(w.sample(3700))
        w.command({"action": "enabled", "value": False})
        self.assertIsNone(w.sample(200))

    def test_controls_and_single_flight(self):
        w = self.worker
        w.command({"action": "calibrate_on_start", "value": False})
        w.command({"action": "periodic", "value": False})
        self.assertEqual(w.task(True, 0), "poll")
        w.busy = False
        self.assertEqual(w.task(True, 5000), "poll")
        w.busy = False
        w.command({"action": "test"})
        with self.assertRaises(ValueError):
            w.command({"action": "calibrate"})
        self.assertEqual(w.task(False, 5001), "test")
        with self.assertRaises(ValueError):
            w.command({"action": "set_url", "url": "https://example.org"})

    def test_tls_client(self):
        with (
            patch("radio_sync.remote.ssl.create_default_context") as context,
            patch("radio_sync.remote.http.client.HTTPSConnection") as client,
        ):
            conn = client.return_value
            conn.getresponse.return_value.status = 200
            conn.getresponse.return_value.read.return_value = b"{}"
            self.assertEqual(fetch(self.worker.profile.sync), {})
            conn.request.assert_called_once_with("GET", "/timing")
            context.return_value.load_cert_chain.assert_called_once_with("hidden", "hidden")
            conn.getresponse.return_value.status = 302
            with self.assertRaises(ValueError):
                fetch(self.worker.profile.sync)
            self.assertEqual(conn.close.call_count, 2)


@unittest.skipUnless(
    importlib.util.find_spec("numpy") and importlib.util.find_spec("scipy"),
    "Optional DSP dependencies",
)
class ReceiverTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Import native extensions outside the temporary driver module patches.
        importlib.import_module("radio_sync.correlation")

    def test_correlation_and_timing(self):
        import numpy as np

        from radio_sync.calibration import estimate
        from radio_sync.correlation import match_audio

        rng = np.random.default_rng(42)
        audio = rng.normal(size=12000 * 30)
        fm = audio[120000:240000] + rng.normal(size=120000) * 0.25
        blocks = [(100 + i, b"", {}) for i in range(30)]
        blocks[4][2].update(song_spot="M", TPID="4")
        ref = SimpleNamespace(blocks=blocks, audio=lambda: (audio, np.arange(30)))
        row = {"trackId": 4, "startTime": 62, "trackDuration": 120}
        data = estimate(ref, 70, fm, [row], profile())
        self.assertEqual(
            (
                data["station"],
                data["sections"],
                data["stream_delay_seconds"],
                data["fm_clock_offset_seconds"],
            ),
            ("T1", 3, 40, -1.5),
        )
        with self.assertRaises(ValueError):
            match_audio(rng.normal(size=120000), audio)
        with self.assertRaises(ValueError):
            estimate(ref, 70, fm, [], profile())

    def test_stalled_history_uses_audio_lag_only_after_transition(self):
        from radio_sync import calibration

        p = Profile.read(
            dict(
                BASE,
                metadata={"provider": "iheart", "station_id": 42},
                sync={"provider": "rtl_sdr"},
            )
        )
        row = {"startTime": 100, "trackDuration": 120}
        with (
            patch.object(calibration, "history", return_value=[row]),
            patch.object(calibration.time, "time", return_value=300),
            patch.object(calibration, "measure_stream", return_value=SAMPLE) as audio,
            patch.object(calibration, "measure") as full,
        ):
            timing = calibration.measure_local(p, None)
            audio.assert_called_once_with(p, None)
            full.assert_not_called()
            row["startTime"] = 290
            calibration.measure_local(p, None)
            full.assert_called_once_with(p, None)
        live = dict(TRACK, station_music=True)
        self.assertIsNone(position(p, None, live, timing)[1])
        live["observed_transition"] = True
        track, applied = position(p, None, live, timing)
        self.assertEqual(applied, timing)
        self.assertEqual(track["elapsed"], live["elapsed"] + timing["stream_delay_seconds"])

    def test_waveform_confirmation_requires_unique_aligned_sections(self):
        import numpy as np

        from radio_sync.correlation import waveform_match

        rng = np.random.default_rng(13)
        web = rng.normal(size=12000 * 30)
        fm = web[36000:180000] + rng.normal(size=144000) * 0.7
        delay, quality, sections = waveform_match(fm, web, 3.01)
        self.assertAlmostEqual(delay, 3, places=3)
        self.assertGreater(quality, 0.34)
        self.assertEqual(sections, 3)
        with self.assertRaises(ValueError):
            waveform_match(fm, web, 4)
        with self.assertRaises(ValueError):
            waveform_match(fm, np.tile(web, 2), 3)
        fm[48000:] = rng.normal(size=96000)
        with self.assertRaises(ValueError):
            waveform_match(fm, web, 3)

    def test_audio_and_overflow(self):
        import numpy as np

        from radio_sync.receivers import receive

        driver = MagicMock()
        driver.query_devices.return_value = {"default_samplerate": 48000}
        stream = driver.InputStream.return_value.__enter__.return_value
        stream.latency = 0
        waveform = np.sin(np.arange(48000)[:, None] / 5)
        stream.read.return_value = (waveform, False)
        with patch.dict(sys.modules, sounddevice=driver):
            _, audio = receive(profile("audio_input"), 1)
            self.assertEqual(len(audio), 12000)
            stream.read.return_value = (waveform, True)
            with self.assertRaises(RuntimeError):
                receive(profile("audio_input"), 1)
            self.assertEqual(driver.InputStream.return_value.__exit__.call_count, 2)

    def test_sdr_closes_on_failure(self):
        from radio_sync.receivers import receive

        driver = MagicMock()
        driver.SoapySDRKwargs.side_effect = dict
        radio = driver.Device.return_value
        radio.getNumChannels.return_value = 2
        radio.getSampleRate.return_value = 2000000
        radio.activateStream.return_value = 0
        radio.readStream.return_value.ret = -1
        with patch.dict(sys.modules, SoapySDR=driver):
            for provider in ("rtl_sdr", "soapy_sdr"):
                with self.assertRaises(RuntimeError):
                    receive(profile(provider, gain_db=35, device={"serial": "00123"}), 1)
            self.assertEqual(radio.closeStream.call_count, 2)
            self.assertEqual(radio.deactivateStream.call_count, 2)
            self.assertEqual(driver.Device.call_args_list[0].args[0]["driver"], "rtlsdr")
            self.assertEqual(driver.Device.call_args_list[0].args[0]["serial"], "00123")
            self.assertEqual(radio.setGain.call_args.args[2], 35)
