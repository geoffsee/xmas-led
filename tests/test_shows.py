"""Tests for effects.shows modes."""

from __future__ import annotations

import unittest

from effects.shows import RENDERERS
from tests.support import assert_valid_frame, frame, mean_brightness


class ShowsContractTests(unittest.TestCase):
    def test_every_show_mode_registered(self):
        expected = {
            "duskintro",
            "spinup",
            "climbbloom",
            "palettetour",
            "weatherpass",
            "dawnoutro",
            "lighttoss",
            "gravity",
            "collision",
            "curtain",
            "fountain",
            "freeze",
            "grandfinale",
        }
        self.assertEqual(set(RENDERERS), expected)

    def test_every_show_mode_returns_valid_rgb(self):
        for mode in RENDERERS:
            with self.subTest(mode=mode):
                assert_valid_frame(self, frame(mode, t=1.0))
                assert_valid_frame(self, frame(mode, t=8.0))


class ShowsBehaviorTests(unittest.TestCase):
    def test_duskintro_starts_dim(self):
        early = mean_brightness(frame("duskintro", t=0.5))
        late = mean_brightness(frame("duskintro", t=8.0))
        self.assertLess(early, late)

    def test_spinup_counter_phase_differs_by_port(self):
        # Mid show is counter-rotate phase
        t = 9.0  # within 18s period, u ~ 0.5
        self.assertNotEqual(
            frame("spinup", t=t, port=0),
            frame("spinup", t=t, port=1),
        )

    def test_spinup_twins_phase_ports_match(self):
        t = 1.0  # early twins phase
        self.assertEqual(
            frame("spinup", t=t, port=0),
            frame("spinup", t=t, port=1),
        )

    def test_climbbloom_phases_change(self):
        climb = frame("climbbloom", t=2.0)
        candy = frame("climbbloom", t=10.0)
        self.assertNotEqual(climb, candy)

    def test_palettetour_matches_palettelock_shape(self):
        # Same underlying palette lock renderer
        self.assertEqual(
            frame("palettetour", t=3.0),
            frame("palettelock", t=3.0),
        )

    def test_weatherpass_phases_change(self):
        a = frame("weatherpass", t=2.0)
        b = frame("weatherpass", t=14.0)
        c = frame("weatherpass", t=20.0)
        self.assertTrue(a != b or b != c)

    def test_dawnoutro_dims_late(self):
        early = mean_brightness(frame("dawnoutro", t=1.0))
        late = mean_brightness(frame("dawnoutro", t=15.0))
        self.assertGreater(early, late)


if __name__ == "__main__":
    unittest.main()
