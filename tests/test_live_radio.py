import importlib.util
import sys
import tempfile
import time
import unittest
from unittest.mock import MagicMock, patch

from radio_sync.profile import Profile
from radio_sync.scheduler import Scheduler


class LocalFMTests(unittest.TestCase):
    def setUp(self):
        self.profile = Profile.read(
            {
                "name": "Example FM",
                "id": "example-fm",
                "frequency_mhz": 99.9,
                "stream_url": "https://example.org/live",
                "sync": {"provider": "rtl_sdr", "prefer_hd": True, "interval_minutes": 1},
            }
        )

    def test_missing_receiver_keeps_stream_clock_without_remote_request(self):
        profile = self.profile
        self.assertEqual(profile.provider, "rtl_sdr")
        self.assertEqual(profile.frequency, 99.9)
        scheduler = Scheduler(profile)
        with (
            patch.dict(sys.modules, numpy=MagicMock()),
            patch("radio_sync.scheduler.fetch") as remote,
            patch.object(scheduler.live, "capture", side_effect=RuntimeError) as receive,
        ):
            scheduler.command({"action": "test"})
            scheduler.run_once(True)
            receive.assert_called_once_with(3)
            remote.assert_not_called()
        self.assertIsNone(scheduler.sample(time.time()))
        self.assertIn("unavailable", scheduler.status)

    def test_next_calibration_starts_as_soon_as_long_measurement_finishes(self):
        worker = Scheduler(self.profile)
        self.assertTrue(worker.public()["listen"])
        self.assertEqual(worker.task(True, 0), "auto")
        self.assertIsNone(worker.task(True, 130))
        worker.busy = False
        self.assertEqual(worker.task(True, 131), "auto")
        worker.busy = False
        self.assertIsNone(worker.task(False, 300))

    def test_listeners_share_one_receiver_and_release_it(self):
        import threading

        from radio_sync.live import LiveFM

        started = threading.Event()
        publish = threading.Event()

        def fake_blocks(profile):
            started.set()
            while publish.wait(3):
                publish.clear()
                yield 1, b"audio"

        live = LiveFM(MagicMock(sync={}))
        with patch("radio_sync.live.blocks", side_effect=fake_blocks) as source:
            with live.subscribe() as first, live.subscribe() as second:
                self.assertTrue(started.wait(2))
                worker = live.worker
                publish.set()
                self.assertEqual(first(), ("Analog FM", 1, b"audio"))
                self.assertEqual(second(), ("Analog FM", 1, b"audio"))
                self.assertEqual(source.call_count, 1)
            publish.set()
            worker.join(2)
            self.assertFalse(worker.is_alive())
            self.assertEqual(live.users, 0)

    def test_lost_hd_switches_to_analog_and_rejects_mixed_calibration(self):
        from radio_sync.live import LiveFM

        live = LiveFM(MagicMock(sync={"prefer_hd": True}))

        def digital(profile):
            yield 1, b"digital"
            raise TimeoutError("lost sync")

        with (
            patch("radio_sync.hd.hd_blocks", side_effect=digital) as hd,
            patch(
                "radio_sync.live.blocks", side_effect=lambda profile: (x for x in [(2, b"analog")])
            ),
        ):
            self.assertEqual(
                list(live._sources()), [("HD1", 1, b"digital"), ("Analog FM", 2, b"analog")]
            )
            self.assertEqual(list(live._sources()), [("Analog FM", 2, b"analog")])
            self.assertEqual(hd.call_count, 1)

        with patch.object(live, "subscribe") as sub:
            sub.return_value.__enter__.return_value.side_effect = [
                ("HD1", 1, b"digital"),
                ("Analog FM", 1.25, b"analog"),
            ]
            with self.assertRaisesRegex(RuntimeError, "Broadcast changed"):
                live.capture(1)

    def test_timing_cannot_cross_broadcasts(self):
        worker = Scheduler(self.profile)
        worker.reading = {
            "station": "example-fm",
            "frequency_mhz": 99.9,
            "measured_at": 100,
            "confidence": 0.7,
            "valid_for_seconds": 3600,
            "stream_delay_seconds": 20,
        }
        worker.live.source = worker.reading_source = "HD1"
        self.assertIsNotNone(worker.sample(110))
        worker.live.source = "Analog FM"
        self.assertIsNone(worker.sample(110))

    def test_digital_audio_stays_on_hd1(self):
        live = Scheduler(self.profile).live

        def digital(profile):
            while True:
                yield 1, b"digital"

        with (
            patch("radio_sync.hd.hd_blocks", side_effect=digital),
            patch("radio_sync.live.blocks") as analog,
        ):
            source = live._sources()
            self.assertEqual(next(source), ("HD1", 1, b"digital"))
            source.close()
            analog.assert_not_called()
            self.assertFalse(live.probing)

    @unittest.skipUnless(
        importlib.util.find_spec("numpy") and importlib.util.find_spec("scipy"),
        "Optional DSP dependencies",
    )
    def test_hd_decoder_requires_audio_then_outputs_quarter_seconds(self):
        import numpy as np

        from radio_sync.hd import decode

        with tempfile.TemporaryFile() as pcm:
            pcm.write(bytes(44100 * 8))
            pcm.seek(0)
            with self.assertRaises(RuntimeError):
                next(decode(pcm))
            tone = np.sin(2 * np.pi * 440 * np.arange(88200) / 44100)
            pcm.write(np.repeat(tone * 15000, 2).astype("<i2").tobytes())
            pcm.seek(0)
            stream = decode(pcm)
            first, samples = next(stream)
            self.assertEqual(len(samples), 3000)
            self.assertEqual(np.argmax(abs(np.fft.rfft(samples))), 110)
            self.assertAlmostEqual(next(stream)[0] - first, 0.25)

    def test_dashboard_streams_audio_and_closes_subscription(self):
        import threading
        from http.client import HTTPConnection
        from http.server import ThreadingHTTPServer

        import web_ui

        worker = Scheduler(self.profile)
        closed = threading.Event()

        def packets():
            try:
                yield b"one"
                yield b"two"
            finally:
                closed.set()

        with (
            patch.object(web_ui, "_radio", worker),
            patch.object(worker.live, "mp3", side_effect=packets),
            ThreadingHTTPServer(("127.0.0.1", 0), web_ui.Handler) as server,
        ):
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            client = HTTPConnection(*server.server_address, timeout=3)
            try:
                client.request("GET", "/api/radio/live.mp3")
                response = client.getresponse()
                self.assertEqual(response.status, 200)
                self.assertEqual(response.getheader("Content-Type"), "audio/mpeg")
                self.assertEqual(response.getheader("Cache-Control"), "no-store")
                self.assertEqual(response.read(), b"onetwo")
                self.assertTrue(closed.is_set())
            finally:
                client.close()
                server.shutdown()
                thread.join()
