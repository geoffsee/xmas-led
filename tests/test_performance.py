"""The station, rotation learner and offline preview share one beat grid."""

import base64
import struct
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path

from effects import MODES, render_effect
from effects.duet import GESTURES
from music.auto import template_analysis
from music.catalog import Catalog
from music.compile import compile_analysis, validate_program
from music.midi import MidiLibrary, read_score
from music.performance import beat_at, direct, render_port, station_scene, tempo_at
from music.rehearse import comparison
from pi.pixel_output import rgb_bytes


def program(duration):
    analysis = template_analysis({"title": "Winter Lights", "artist": "Demo", "duration": duration})
    show = compile_analysis(analysis)
    show["performance"] = direct(show, analysis, MODES)
    return show


class PerformanceTests(unittest.TestCase):
    def test_phrase_pairs_and_finale(self):
        for duration in (45, 60, 178.5, 600):
            show = program(duration)
            self.assertEqual(show, program(duration))
            self.assertFalse(validate_program(show["clips"], show["events"]))
            self.assertEqual(
                [s["role"] for s in show["sections"][-3:]], ["build", "finale", "outro"]
            )
            for left, right in zip(show["clips"][::2], show["clips"][1::2], strict=True):
                for key in ("mode", "start", "speed", "duration"):
                    self.assertEqual(left[key], right[key])
            self.assertLess(max(c["duration"] for c in show["clips"]), 12.01)

    def test_keep_authored_charts_and_restricted_palettes(self):
        analysis = template_analysis({"title": "Demo", "duration": 150})
        show = compile_analysis(analysis)
        before = deepcopy(show)
        direct(show, None, MODES)
        self.assertEqual(show, before)
        direct(show, analysis, set(MODES) - {"gravity"})
        self.assertEqual(show, before)

    def test_framing(self):
        show = program(180)

        def pixels(mode, port, role):
            cue = next(s for s in show["sections"] if s["role"] == role)
            t = cue["start"] + 0.1
            _, _, _, beat, d = station_scene(show, t, 180, {}, 12, True)
            self.assertEqual(beat, 12)
            plan = {"mode": mode, "speed": 0.4, "effect_time": t}
            return render_port(plan, 150, t, port, (220, 20, 0), {}, [], d)

        self.assertNotEqual(pixels("gravity", 0, "verse"), pixels("gravity", 1, "verse"))
        for mode in ("gravity", "fountain"):
            self.assertEqual(pixels(mode, 0, "chorus"), pixels(mode, 1, "chorus"))

    def test_offline_comparison(self):
        with tempfile.TemporaryDirectory() as tmp:
            demo = comparison(("Demo", "Snow", 45), MidiLibrary(tmp), Catalog(tmp), 1)
            for side in ("before", "after"):
                self.assertEqual(len(base64.b64decode(demo[side])), 45 * (150 + 149) * 3)
            self.assertNotEqual(demo["before"], demo["after"])
            self.assertTrue(all(s["look"] for s in demo["sections"]))

    def test_gesture_frames_and_freeze(self):
        def pixels(mode, t, port=0):
            return render_effect(mode, 150 - port, t, 1, port, (15, 182, 103))

        for mode in GESTURES:
            for port in (0, 1):
                self.assertEqual(len(rgb_bytes(pixels(mode, 1, port), "GRB")), 3 * (150 - port))
                self.assertNotEqual(pixels(mode, 0.35, port), pixels(mode, 1.83, port))
        self.assertEqual(pixels("freeze", 5.1), pixels("freeze", 5.9))
        self.assertNotEqual(pixels("freeze", 5.9), pixels("freeze", 6.4))
        for t, leader in ((0.5, 0), (1.5, 1)):
            self.assertGreater(
                max(map(sum, pixels("lighttoss", t, leader))),
                max(map(sum, pixels("lighttoss", t, 1 - leader))),
            )

    def test_tempo_change_and_duration_tiebreak(self):
        with tempfile.TemporaryDirectory() as root:
            for name, tempo in [("a", 500000), ("b", 1000000)]:
                body = bytearray()
                for i in range(21):
                    if i == 10:
                        body.extend(b"\x60\xff\x51\x03" + tempo.to_bytes(3, "big"))
                    body.extend(bytes([0 if i in (0, 10) else 96, 0x90, 60, 80]))
                Path(root, f"Silver Bells {name}.mid").write_bytes(
                    struct.pack(">4sIHHH4sI", b"MThd", 6, 0, 1, 96, b"MTrk", len(body)) + body
                )
            path = MidiLibrary(root).match("Band", "Silver Bells", 15)
            self.assertEqual(path.name, "Silver Bells b.mid")
            score = read_score(path)
            self.assertAlmostEqual(beat_at(score["beats"], 5.5), 10.5)
            self.assertEqual(tempo_at({"performance": score}, 6, None), 60)
