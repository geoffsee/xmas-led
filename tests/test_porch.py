import json
import tempfile
import unittest
from pathlib import Path

from effects import MODE_CATEGORY, render_effect
from effects.porch import LABELS, ORDER, geometry
from music.choreography import show_id
from music.performance import render_port, station_scene
from music.regenerate import regenerate
from tests.test_music import _write_band


class PorchTests(unittest.TestCase):
    def test_geometry_and_winding(self):
        self.assertEqual(geometry(5, 1, 0, True), geometry(5, 1, 0, False)[::-1])
        self.assertEqual(geometry(5, -1, 0.5, False)[1], (0.25, 0.25))

    def test_tour_and_individual_scenes_match(self):
        for index, name in enumerate(ORDER):
            self.assertEqual(MODE_CATEGORY[name], "porch")
            for port in range(2):

                def frame(mode, t, port=port):
                    return render_effect(mode, 150 - port, t, 1, port, (0, 0, 0))

                self.assertEqual(frame("porchtour", 8 * index + 3), frame(name, 3))
                self.assertGreater(len({tuple(frame(name, t / 8)) for t in range(64)}), 8)

    def test_station_gesture_tracks_beats_across_a_tempo_change(self):
        show = {
            "sections": [{"start": 0, "end": 6, "role": "verse"}],
            "performance": {
                "beats": [0, 0.5, 1, 1.5, 2, 3, 4, 5, 6],
                "generated": True,
                "broad": False,
            },
        }
        # Four of eight beats have elapsed after only two seconds.
        *_, direction = station_scene(show, 2, 6, {}, 0, False)
        plan = {"mode": "liquidtransfer", "speed": 0.8, "effect_time": 2}
        black = (0, 0, 0)
        for port in (0, 1):
            self.assertEqual(
                render_port(plan, 150, 2, port, black, {}, [], direction),
                render_effect("liquidtransfer", 150, 4, 1, port, black),
            )

    def test_snowball_crosses_the_walkway(self):
        def peak(t, port):
            return max(max(c) for c in render_effect("snowball", 150, t, 1, port, (0, 0, 0)))

        self.assertGreater(peak(1, 0), peak(1, 1))
        self.assertGreater(peak(3, 1), peak(3, 0))


class RebuildTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.shows = self.root / "shows"
        self.shows.mkdir()
        _write_band(self.root / "song.mid")
        self.key = show_id("Band", "Carol of the Bells")
        self.old = {
            "artist": "Band",
            "title": "Carol of the Bells",
            "duration": 60,
            "recording_id": self.key,
            "generated": True,
            "compiler": "choreography-v1",
            "score_file": "song.mid",
        }
        self.path = self.shows / (self.key + ".json")
        self.path.write_text(json.dumps(self.old))

    def test_preview_apply_backup_and_repeat(self):
        original = self.path.read_bytes()
        regenerate(self.shows, self.root)
        self.assertEqual(self.path.read_bytes(), original)
        regenerate(self.shows, self.root, apply=True)
        (backup,) = self.root.glob("shows-before-*")
        self.assertEqual((backup / self.path.name).read_bytes(), original)
        result = json.loads(self.path.read_bytes())
        self.assertTrue(any(c["mode"] in LABELS for c in result["clips"]))
        self.assertEqual(regenerate(self.shows, self.root, apply=True)["unchanged"], 1)

    def test_missing_score_prevents_partial_write(self):
        key = show_id("Band", "Lost")
        (self.shows / (key + ".json")).write_text(
            json.dumps(dict(self.old, recording_id=key, title="Lost", score_file="lost.mid"))
        )
        with self.assertRaisesRegex(ValueError, "lost.mid"):
            regenerate(self.shows, self.root, apply=True)
        self.assertEqual(json.loads(self.path.read_text()), self.old)
        self.assertFalse(list(self.root.glob("shows-before-*")))

    def test_preserve_unmarked_catalog(self):
        del self.old["generated"]
        self.path.write_text(json.dumps(self.old))
        self.assertEqual(regenerate(self.shows, self.root, apply=True)["preserved"], 1)
        self.assertEqual(json.loads(self.path.read_text()), self.old)
