import tempfile
import unittest
from pathlib import Path

from effects import MODES
from music.auto import adopt_station_track
from music.catalog import Catalog
from music.choreography import show_id
from music.clock import fresh_clock
from music.midi import MidiLibrary
from music.rotation import Rotation
from music.show import fresh_music
from music.stage import Stage, accent, scene_at
from music.tempo import BeatLock, TempoTracker, phase_estimate
from tests.test_music import _write_band


class StageTests(unittest.TestCase):
    def test_steady_tone_is_not_a_120_bpm_pulse(self):
        tracker = TempoTracker()
        for i in range(36):
            tracker.push(b"\x00\x40" * 2000, i / 4, 8000)
        self.assertIsNone(tracker.bpm)
        self.assertIsNone(tracker.phase)

    def test_live_phase_ignores_missing_beats_and_stops_on_speech(self):
        hits = [0.1 + i * 0.5 for i in range(16) if i not in (2, 7)]
        bpm, confidence, age = phase_estimate(hits, 7.7)
        self.assertEqual(bpm, 120)
        self.assertAlmostEqual(age, 0.1)
        self.assertGreater(confidence, 0.9)
        lock = BeatLock()
        for t in (7.7, 7.95, 8.2):
            lock.observe({"beat_age": (t - 0.1) % 0.5, "bpm": bpm}, t)
        ph, beat, locked = lock.timing(8.2, 8.2, 120, 0)
        self.assertTrue(locked)
        self.assertAlmostEqual(beat % 1, 0.2)
        self.assertLess(abs(ph - 8.2), 0.002)
        self.assertFalse(lock.timing(10, 10, 120, 0)[2])
        lock.observe({"speech": True}, 8.25)
        self.assertFalse(lock.timing(8.25, 8.25, 120, 0)[2])

    def test_mirror_relay_and_blackout(self):
        black = [(0, 0, 0)] * 100
        left, right = black.copy(), black.copy()
        accent(left, "relay", 0.25, 0)
        accent(right, "relay", 0.25, 1)
        self.assertNotEqual(left, black)
        self.assertEqual(right, black)
        stage = Stage()
        old = stage.paint(left, 0, ("A", "A"), 2, 1, "off", 0)
        self.assertEqual(old, stage.paint(black, 0, ("B", "B"), 2.1, 1, "off", 0))
        self.assertEqual(black, stage.paint(black, 0, None, 2.11, 0, "off", 0))

    def test_crescendo_and_fade(self):
        sections = [
            {"role": "verse", "start": 0, "end": 10},
            {"role": "chorus", "start": 10, "end": 20},
        ]
        levels = [scene_at(sections, t, 20)[1] for t in (5, 9, 11, 19.9)]
        self.assertLess(levels[0], levels[1])
        self.assertLess(levels[1], levels[2])
        self.assertLess(levels[3], 0.1)

    def test_history_generation_recall_and_no_overwrite(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_band(root / "Silent Night.mid")
            library = MidiLibrary(root)
            catalog = Catalog(root / "shows")
            journal = Rotation(root / "rotation.sqlite3")
            track = {
                "artist": "Band",
                "title": "Silent Night",
                "duration": 150,
                "elapsed": 3,
                "track_id": "7",
            }
            journal.observe(track, {}, library, catalog, True)
            self.assertEqual(journal.recent()[0]["status"], "generated")
            key = show_id("Band", "Silent Night")
            saved = catalog.load(key)
            arr = {"clock": fresh_clock(), "clips": []}
            music = dict(fresh_music(), autonomous=True)
            self.assertTrue(
                adopt_station_track(music, arr, dict(track, duration=147), catalog, 5, MODES)
            )
            self.assertEqual(music["recording_id"], key)
            self.assertAlmostEqual(arr["sections"][-1]["end"], 147)
            journal.observe(
                dict(track, title="Missing Song", track_id="8"), {}, library, catalog, True
            )
            self.assertIn("no MIDI", [r["status"] for r in journal.recent()])
            journal.observe(track, {}, library, catalog, True)
            self.assertEqual(catalog.load(key), saved)
