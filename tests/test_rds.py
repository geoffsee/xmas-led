import importlib.util
import threading
import unittest

from radio_sync.rds import RadioText, item, select


class RadioTextTests(unittest.TestCase):
    def test_confirm_expire_and_recover(self):
        r = RadioText()
        r.changed = threading.Event()
        packet = {"pi": "0x1234", "group": "2A", "radiotext": "Now playing: Snow by Band"}
        r.observe(packet, 1)
        self.assertIsNone(r.current(2))
        r.observe(dict(packet, pi="0xaaaa"), 3)
        self.assertIsNone(r.current(3))
        r.observe(packet, 4)
        r.observe(packet, 6)
        self.assertTrue(r.changed.is_set())
        track = r.current(7)
        self.assertEqual((track["title"], track["artist"], track["elapsed"]), ("Snow", "Band", 3))
        self.assertIsNone(r.current(22))
        r.observe(dict(packet, radiotext_plus={"item_running": False}), 23)
        self.assertIsNone(r.current(23))

    def test_explicit_tags_and_no_promos(self):
        tags = [
            {"content-type": "item.title", "data": "Song"},
            {"content-type": "item.artist", "data": "Band"},
        ]
        self.assertEqual(item({"radiotext_plus": {"tags": tags}}), ("Song", "Band"))
        self.assertIsNone(item({"radiotext": "Your home for music"}))
        self.assertIsNone(item({"radiotext": "Sponsored by A Local Store"}))

    def test_timing_only_transfers_on_match(self):
        early = {"artist": "Band", "title": "Snow", "elapsed": 3}
        previous = {"artist": "Band", "title": "Sun", "elapsed": 102}
        measured = {"artist": "BAND", "title": "Snow!", "elapsed": 21}
        timing = {"stream_delay_seconds": 20}
        self.assertEqual(select(early, previous, timing), (early, None, True))
        self.assertEqual(select(early, measured, timing), (measured, timing, True))
        self.assertEqual(select(None, measured, timing), (measured, timing, False))
        self.assertEqual(select(early, dict(previous, elapsed=1), timing)[2], False)

    @unittest.skipUnless(importlib.util.find_spec("scipy"), "DSP dependencies")
    def test_multiplex_precedes_narrow_filter_and_leaves_audio_intact(self):
        import numpy as np

        from radio_sync.correlation import demod_iq

        data = np.exp(2j * np.pi * np.arange(500000) / 8).astype(np.complex64)
        samples = []
        actual = demod_iq(data, True, multiplex=samples.append)
        np.testing.assert_array_equal(actual, demod_iq(data, True))
        self.assertEqual(len(samples[0]), 62499)
        self.assertEqual(len(actual), 3000)
