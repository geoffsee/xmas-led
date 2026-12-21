import unittest
from unittest.mock import patch

from effects import MODE_CATEGORY, render_effect
from tests.support import SOLID, assert_valid_frame


def rain(t, port=0, n=150, speed=1):
    return render_effect("rainstick", n, t, speed, port, SOLID)


class RainstickTests(unittest.TestCase):
    def test_continuous_flow_across_loop(self):
        self.assertEqual(MODE_CATEGORY["rainstick"], "atmosphere")
        for port in (0, 1):
            for i in range(161):
                self.assertGreater(max(g for _, g, _ in rain(i / 40, port)[20:-20]), 60)
            self.assertEqual(rain(4, port), rain(0, port))

    def test_each_bead_falls_on_every_pass(self):
        bead = ((0.0, 1.2, 6, 1.0),)
        with patch("effects.rainstick._PATTERNS", (bead, bead)):
            for start in (0, 4):
                peaks = [
                    max(range(150), key=lambda i: sum(frame[i]))
                    for frame in (rain(start + k / 40) for k in range(3, 48))
                ]
                self.assertEqual(peaks, sorted(peaks, reverse=True))
                self.assertGreater(peaks[0] - peaks[-1], 120)

    def test_stagger_and_speed(self):
        self.assertNotEqual(rain(1.5), rain(1.5, 1))
        self.assertEqual(rain(1.5), rain(3.75, speed=0.4))
        self.assertEqual(rain(1.5), rain(9.5))

    def test_beads_are_visible_and_stay_in_palette(self):
        for n in (1, 8, 149, 150, 170):
            out = rain(1.6, n=n)
            assert_valid_frame(self, out, n)
            self.assertTrue(all(g >= b >= r for r, g, b in out))
        self.assertGreater(sum(g > 75 for r, g, b in rain(1.6)[20:-20]), 8)
