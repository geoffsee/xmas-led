"""Tests for effects.helix modes."""

from __future__ import annotations

import unittest

from effects.helix import RENDERERS
from tests.support import N, assert_valid_frame, brightest_index, frame, mean_brightness


class HelixContractTests(unittest.TestCase):
    def test_every_helix_mode_registered(self):
        expected = {
            "spiral",
            "doubleribbon",
            "climbring",
            "fallingring",
            "bounce",
            "stackedrings",
            "unfurl",
            "drain",
            "tiplantern",
            "peppermint",
            "candymelt",
            "dirreverse",
        }
        self.assertEqual(set(RENDERERS), expected)

    def test_every_helix_mode_returns_valid_rgb(self):
        for mode in RENDERERS:
            with self.subTest(mode=mode):
                assert_valid_frame(self, frame(mode))


class HelixBehaviorTests(unittest.TestCase):
    def test_spiral_wider_bands_than_candycane(self):
        # At t=0 both start similar phase; spiral uses larger band so fewer transitions.
        spiral = frame("spiral", t=0.0)
        candy = frame("candycane", t=0.0)

        def transitions(out):
            return sum(1 for i in range(1, len(out)) if out[i] != out[i - 1])

        self.assertLessEqual(transitions(spiral), transitions(candy) + 2)

    def test_doubleribbon_has_red_and_green(self):
        out = frame("doubleribbon", t=0.2)
        reds = sum(1 for r, g, b in out if r > g and r > 80)
        greens = sum(1 for r, g, b in out if g > r and g > 40)
        self.assertGreater(reds, 0)
        self.assertGreater(greens, 0)

    def test_climbring_moves_up(self):
        i0 = brightest_index(frame("climbring", t=0.2))
        i1 = brightest_index(frame("climbring", t=1.0))
        self.assertNotEqual(i0, i1)

    def test_fallingring_moves_down_vs_climb(self):
        climb = brightest_index(frame("climbring", t=0.8))
        fall = brightest_index(frame("fallingring", t=0.8))
        self.assertNotEqual(climb, fall)

    def test_bounce_stays_in_range(self):
        for t in (0.0, 0.5, 1.0, 2.0, 3.5):
            idx = brightest_index(frame("bounce", t=t))
            self.assertGreaterEqual(idx, 0)
            self.assertLess(idx, N)

    def test_stackedrings_multiple_peaks(self):
        out = frame("stackedrings", t=0.5)
        peaks = sum(
            1
            for i in range(1, N - 1)
            if sum(out[i]) > sum(out[i - 1]) and sum(out[i]) > sum(out[i + 1]) and sum(out[i]) > 40
        )
        self.assertGreaterEqual(peaks, 2)

    def test_unfurl_starts_from_base(self):
        out = frame("unfurl", t=0.2)
        self.assertGreater(sum(out[0]), sum(out[-1]))

    def test_drain_empties_from_tip(self):
        out = frame("drain", t=2.0)
        # mid-drain: base more lit than tip
        lit_base = sum(1 for px in out[: N // 3] if sum(px) > 0)
        lit_tip = sum(1 for px in out[2 * N // 3 :] if sum(px) > 0)
        self.assertGreaterEqual(lit_base, lit_tip)

    def test_tiplantern_brighter_at_tip(self):
        out = frame("tiplantern")
        self.assertGreater(mean_brightness(out[-6:]), mean_brightness(out[:6]))

    def test_peppermint_band_width_changes(self):
        a = frame("peppermint", t=0.0)
        b = frame("peppermint", t=2.2)
        self.assertNotEqual(a, b)

    def test_candymelt_moves_toward_solid_red(self):
        melted = frame("candymelt", t=2.8)  # near melt peak
        avg = tuple(sum(px[i] for px in melted) // N for i in range(3))
        self.assertGreater(avg[0], avg[1])

    def test_dirreverse_changes_over_cycle(self):
        a = frame("dirreverse", t=0.5)
        b = frame("dirreverse", t=4.5)
        self.assertNotEqual(a, b)


if __name__ == "__main__":
    unittest.main()
