import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from effects import MODES
from music.auto import adopt_station_track
from music.catalog import Catalog
from music.clock import fresh_clock
from music.headliners import compile_sheet, sheets
from music.midi import MidiLibrary
from music.show import fresh_music


class HeadlinerTests(unittest.TestCase):
    def test_every_arrangement_replays_without_its_source(self):
        with TemporaryDirectory() as root:
            catalog = Catalog(root)
            library = MidiLibrary(Path(root) / "empty")
            names = set()
            for sheet in sheets():
                with self.subTest(artist=sheet[0], title=sheet[1]):
                    show = compile_sheet(sheet, library)
                    names.add(show["headliner"])
                    self.assertTrue(all(c["left"] == c["right"] for c in show["cues"]))
                    self.assertTrue(25 <= len(show["cues"]) <= 40)
                    self.assertEqual(show["sections"][-1]["role"], "outro")
                    self.assertIn("finale", {s["role"] for s in show["sections"]})
                    self.assertFalse(any(c["mode"] == "alternate" for c in show["clips"]))
                    catalog.save(show["recording_id"], show, replace=False)
                    for ratio in (0.96, 1, 1.08):
                        arr = {"clock": fresh_clock(), "clips": []}
                        music = dict(fresh_music(), autonomous=True)
                        track = {
                            "artist": sheet[0],
                            "title": sheet[1],
                            "duration": sheet[2] * ratio,
                            "elapsed": 10,
                        }
                        self.assertTrue(adopt_station_track(music, arr, track, catalog, 0, MODES))
                        self.assertEqual(music["recording_id"], show["recording_id"])
                        self.assertEqual(len(arr["clips"]), len(show["cues"]) * 2)
            self.assertEqual(len(names), 22)
