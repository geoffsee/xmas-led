import random
import unittest
from collections import deque

from effects import MODES, fresh_fx, render_effect
from music.auto import template_analysis
from music.choreography import _compose
from music.layers import composite
from music.phrases import compose
from music.production import SUBSTITUTE, analyze, dress_live, optimize
from pi.pixel_output import GentleOutput, _signal_color


class ProductionTests(unittest.TestCase):
    def test_transposed_hook_and_dynamics(self):
        sections = [{"start": i, "end": i + 4, "role": "verse"} for i in (0, 4)]
        show = {"sections": sections, "cues": [{"beat": 0}, {"beat": 4}], "duration": 8}
        notes = [
            {"t": i, "pitch": p, "kind": "melody", "v": 0.8, "hold": 1.1}
            for i, p in enumerate((60, 64, 65, 62, 65, 69, 70, 67))
        ]
        notes.extend({"t": t, "kind": "snare", "v": 1} for t in (7.2, 7.5, 7.8))
        a, b = analyze(show, {"beats": list(range(8)), "notes": notes, "key_changes": [4]})
        self.assertEqual(a["motif"], b["motif"])
        self.assertEqual(b["repeat"], 1)
        self.assertTrue(b["modulation"] and b["sustained"] and b["fill"])
        self.assertGreater(b["energy"], a["energy"])

    def test_live_template_label_matches_replacement(self):
        info = {"title": "Winter Lights", "artist": "Demo", "duration": 150}
        analysis = template_analysis(info)
        analysis["notes"] = []
        cues = compose(dict(info, beats=analysis["beats"], sections=analysis["sections"]))
        cues[0].update(left="barbershop", right="barbershop")
        show = _compose(analysis, cues)
        dress_live(show, analysis)
        self.assertIn("Liquid transfer", show["sections"][0]["label"])
        self.assertEqual(show["clips"][0]["mode"], "liquidtransfer")

    def test_repeatable_search_and_layer_output(self):
        info = {"title": "Winter Lights", "artist": "Demo", "duration": 150}
        analysis = template_analysis(info)
        analysis["notes"] = []

        def make(n):
            cues = compose(dict(info, beats=analysis["beats"], sections=analysis["sections"]))
            return optimize(_compose(analysis, cues), analysis, n)

        show = make(32)
        self.assertEqual(show, make(32))
        self.assertGreaterEqual(show["production"]["score"], make(4)["production"]["score"])
        self.assertFalse({c["mode"] for c in show["clips"]}.intersection(SUBSTITUTE))
        section = next(s for s in show["sections"] if s.get("layers"))
        frame = [(0, 0, 0)] * 150
        d = {"section": section, "local": 1, "span_beats": 8}
        self.assertNotEqual(composite(frame, d, [], 0, 0, 0), frame)


class GentleOutputTests(unittest.TestCase):
    def test_strobe_and_opposing_ports(self):
        # Test abrupt black/white and alternating red/blue at 1–30 Hz.
        for half in (1, 2, 3, 4, 5, 6, 10, 15, 30):
            guard = GentleOutput()
            last = None
            edges = deque()
            anchor = 0
            for k in range(360):
                high = (k // half) % 2
                r, b = ((255, 0, 0), (0, 0, 255))[:: 1 if high else -1]
                out = guard.apply([[(255 * high,) * 3, r], [(255 * (1 - high),) * 3, b]], k / 60)
                pixels = out[0] + out[1]
                self.assertLessEqual(max(map(max, pixels)), 80)
                self.assertFalse(any(r > g > b or 5 * r > 3 * (r + g + b) for r, g, b in pixels))
                self.assertNotEqual({_signal_color(c) for c in pixels} - {None}, {"red", "blue"})
                if last:
                    delta = max(
                        abs(a - b)
                        for x, y in zip(last, pixels, strict=True)
                        for a, b in zip(x, y, strict=True)
                    )
                    self.assertLessEqual(delta, 8)
                last = pixels
                level = sum(map(max, pixels)) / len(pixels)
                if abs(level - anchor) >= 26:
                    sign = level > anchor
                    if not edges or edges[-1][1] != sign:
                        edges.append((k, sign))
                    anchor = level
                while edges and k - edges[0][0] >= 60:
                    edges.popleft()
                self.assertLessEqual(len(edges), 2)

    def test_all_modes_and_transitions(self):
        output = GentleOutput()
        rng = random.Random(9)
        fx = fresh_fx()
        last = {}
        for j, mode in enumerate(MODES):
            for k in range(48):
                t = j * 2 + k / 24
                frames = [
                    render_effect(mode, 36, t, 3, p, color, fx, rng)
                    for p, color in enumerate(((255, 0, 0), (0, 0, 255)))
                ]
                pixels = sum(output.apply(frames, t), [])
                for color in {_signal_color(c) for c in pixels} - {None}:
                    other = "red" if color == "blue" else "blue"
                    self.assertGreaterEqual(t - last.get(other, -10), 2)
                    last[color] = t
                self.assertFalse(any(r > g > b or max(r, g, b) > 80 for r, g, b in pixels))

    def test_blackout_stall_and_reenable(self):
        output = GentleOutput()
        on = [[(255, 255, 255)]]
        for i in range(100):
            output.apply(on, i / 60)
        self.assertEqual(output.apply(on, 2), [[(80, 80, 80)]])
        self.assertEqual(output.apply(on, 2.1, off={0}), [[(0, 0, 0)]])
        self.assertEqual(output.apply(on, 200), [[(0, 0, 0)]])
