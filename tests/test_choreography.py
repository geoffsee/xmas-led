"""Author against a real HTTP controller without starting the Art-Net loop."""

import tempfile
import threading
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

import mcp_server
import web_ui
from effects import MODES
from music.auto import adopt_station_track
from music.catalog import Catalog
from music.clock import fresh_clock, resolve_playhead
from music.midi import MidiLibrary
from music.scorepaint import paint_notes
from music.show import fresh_music
from tests.test_music import _write_band


class ChoreographyTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        _write_band(root / "Silver Bells.mid")
        self.catalog = Catalog(root / "shows")
        stack = ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(patch.object(web_ui, "_MIDI_LIBRARY", MidiLibrary(root)))
        stack.enter_context(patch.object(web_ui, "_SHOW_CATALOG", self.catalog))
        stack.enter_context(patch.object(web_ui.Handler, "log_message"))
        server = stack.enter_context(web_ui.ThreadingHTTPServer(("127.0.0.1", 0), web_ui.Handler))
        threading.Thread(
            target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True
        ).start()
        self.addCleanup(server.shutdown)
        self.client = mcp_server.ShowClient(f"http://127.0.0.1:{server.server_port}")
        self.song = {"title": "Silver Bells", "artist": "Example Band", "duration": 60}
        self.first = {
            "beat": 0,
            "label": "Intro",
            "left": "candle",
            "right": "snow",
            "parts": "split",
        }
        self.second = {
            "beat": 4,
            "at": 15,
            "label": "Lift",
            "left": "echo",
            "right": "echo",
            "sweep": "cross",
        }

    def call(self, tool, **kwargs):
        return mcp_server.call_tool(self.client, tool, {**self.song, **kwargs})

    def test_author_then_recall_with_no_midi_or_agent(self):
        before = self.client.get_state()["music"]["recording_id"]
        info = self.call("inspect_midi")
        self.assertIn("melody", info["instruments"])
        cues = [self.first, self.second]
        self.assertFalse(self.call("save_choreography", cues=cues, preview=True)["saved"])
        self.assertEqual(self.catalog.list_ids(), [])
        saved = self.call("save_choreography", cues=cues)
        self.assertTrue(saved["saved"])
        self.assertEqual(self.client.get_state()["music"]["recording_id"], before)
        self.assertEqual(self.call("inspect_midi")["saved_cues"], cues)
        with self.assertRaises(mcp_server.ShowError):
            self.call("save_choreography", cues=cues)
        arr = {"clock": fresh_clock(), "clips": []}
        music = dict(fresh_music(), autonomous=True)
        track = dict(self.song, artist="EXAMPLE BAND", elapsed=17, track_id="42")
        self.assertTrue(adopt_station_track(music, arr, track, self.catalog, 10, MODES))
        self.assertEqual(music["recording_id"], saved["recording_id"])
        self.assertEqual(resolve_playhead(arr, 10), 17)
        self.assertEqual(len(arr["clips"]), 4)
        self.assertEqual(arr["sections"][1]["start"], 15)
        self.assertTrue(any(n["kind"] == "sweep" and n["t"] == 15 for n in arr["notes"]))
        for note in arr["notes"]:
            if note["t"] < 15:
                self.assertEqual(note["port"], 1 if note["kind"] == "melody" else 2)
        track.update(artist="Another Band", track_id="43")
        adopt_station_track(music, arr, track, self.catalog, 11, MODES)
        self.assertNotEqual(music["recording_id"], saved["recording_id"])

    def test_invalid_cues_do_not_write(self):
        for changes in (
            {"beat": 1},
            {"speed": 9},
            {"left": "alternate"},
            {"colors": ["fff"]},
            {"parts": "bogus"},
            {"at": -1},
            {"sweep": "bad"},
        ):
            with self.subTest(changes=changes), self.assertRaises(mcp_server.ShowError):
                self.call("save_choreography", cues=[{**self.first, **changes}])
        self.assertEqual(self.catalog.list_ids(), [])

    def test_note_routing_and_mirrored_sweep(self):
        off = [(0, 0, 0)] * 80
        note = {"kind": "bass", "port": 2, "t": 0, "d": 0.2, "v": 1}
        self.assertEqual(paint_notes(off.copy(), [note], 0.05, 0), off)
        self.assertNotEqual(paint_notes(off.copy(), [note], 0.05, 1), off)
        sweep = {"kind": "sweep", "direction": "cross", "t": 0, "d": 0.4}
        left, right = [paint_notes(off.copy(), [sweep], 0.1, i) for i in range(2)]
        self.assertEqual(left, list(reversed(right)))
        self.assertGreater(sum(left[20]), sum(left[60]))
