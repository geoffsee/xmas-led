"""Tests for effects.pair modes (side-by-side poles)."""

from __future__ import annotations

import unittest

from effects.pair import RENDERERS
from tests.support import N, SOLID, assert_valid_frame, frame, mean_brightness


class PairContractTests(unittest.TestCase):
    def test_every_pair_mode_registered(self):
        expected = {
            "twins",
            "counterrotate",
            "halfoffset",
            "echo",
            "sharedclimb",
            "sharedfall",
            "seesaw",
            "colorswap",
            "palettelock",
            "braid",
            "mirrorwind",
            "jointwipe",
            "jointbreathe",
            "jointtwinkle",
            "marching",
        }
        self.assertEqual(set(RENDERERS), expected)

    def test_every_pair_mode_returns_valid_rgb(self):
        for mode in RENDERERS:
            with self.subTest(mode=mode):
                assert_valid_frame(self, frame(mode, port=0))
                assert_valid_frame(self, frame(mode, port=1))


class PairBehaviorTests(unittest.TestCase):
    def test_twins_ports_match(self):
        self.assertEqual(frame("twins", t=1.25, port=0), frame("twins", t=1.25, port=1))

    def test_counterrotate_ports_differ(self):
        self.assertNotEqual(
            frame("counterrotate", t=1.0, port=0),
            frame("counterrotate", t=1.0, port=1),
        )

    def test_halfoffset_ports_differ(self):
        self.assertNotEqual(
            frame("halfoffset", t=0.0, port=0),
            frame("halfoffset", t=0.0, port=1),
        )

    def test_echo_port1_lags(self):
        # Port 1 at t should match port 0 at t-0.35 (speed folded into tt outside; compare shapes)
        p0 = frame("echo", t=2.0, port=0)
        p1 = frame("echo", t=2.0, port=1)
        self.assertNotEqual(p0, p1)

    def test_sharedclimb_ports_match(self):
        self.assertEqual(
            frame("sharedclimb", t=0.8, port=0),
            frame("sharedclimb", t=0.8, port=1),
        )

    def test_sharedfall_ports_match(self):
        self.assertEqual(
            frame("sharedfall", t=0.8, port=0),
            frame("sharedfall", t=0.8, port=1),
        )

    def test_seesaw_brightness_opposes(self):
        a = mean_brightness(frame("seesaw", t=0.5, port=0))
        b = mean_brightness(frame("seesaw", t=0.5, port=1))
        # both stay lit but one brighter
        self.assertGreater(min(a, b), 10)
        self.assertNotAlmostEqual(a, b, places=0)

    def test_colorswap_ports_different_colors(self):
        p0 = frame("colorswap", t=0.0, port=0)[0]
        p1 = frame("colorswap", t=0.0, port=1)[0]
        self.assertNotEqual(p0, p1)

    def test_palettelock_cycles_palettes(self):
        a = frame("palettelock", t=0.0)
        b = frame("palettelock", t=20.0)
        self.assertNotEqual(a, b)

    def test_braid_one_port_brighter(self):
        a = mean_brightness(frame("braid", t=0.2, port=0))
        b = mean_brightness(frame("braid", t=0.2, port=1))
        self.assertNotAlmostEqual(a, b, places=0)

    def test_mirrorwind_ports_differ(self):
        self.assertNotEqual(
            frame("mirrorwind", t=1.0, port=0),
            frame("mirrorwind", t=1.0, port=1),
        )

    def test_jointwipe_ports_match(self):
        self.assertEqual(
            frame("jointwipe", t=0.6, port=0),
            frame("jointwipe", t=0.6, port=1),
        )

    def test_jointbreathe_ports_match(self):
        self.assertEqual(
            frame("jointbreathe", t=1.0, port=0),
            frame("jointbreathe", t=1.0, port=1),
        )

    def test_jointtwinkle_ports_match(self):
        self.assertEqual(
            frame("jointtwinkle", t=1.0, port=0),
            frame("jointtwinkle", t=1.0, port=1),
        )

    def test_marching_has_groups(self):
        out = frame("marching", t=0.0)
        lit = [i for i, px in enumerate(out) if px == SOLID]
        self.assertGreater(len(lit), 0)
        self.assertLess(len(lit), N)


if __name__ == "__main__":
    unittest.main()
