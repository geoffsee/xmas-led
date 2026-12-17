"""Tests for effects.classic modes."""

from __future__ import annotations

import unittest

from effects.classic import RENDERERS
from tests.support import (
    SOLID,
    N,
    assert_valid_frame,
    brightest_index,
    frame,
    mean_brightness,
)


class ClassicContractTests(unittest.TestCase):
    def test_every_classic_mode_registered(self):
        expected = {
            "solid",
            "candycane",
            "candypulse",
            "rainbow",
            "plasma",
            "comets",
            "embers",
            "fire",
            "sparkle",
            "twinkle",
            "snow",
            "chase",
            "theater",
            "meteor",
            "wipe",
            "icicle",
            "breathe",
            "alternate",
            "mirror",
        }
        self.assertEqual(set(RENDERERS), expected)

    def test_every_classic_mode_returns_valid_rgb(self):
        for mode in RENDERERS:
            with self.subTest(mode=mode):
                assert_valid_frame(self, frame(mode))


class ClassicBehaviorTests(unittest.TestCase):
    def test_solid_is_uniform_tint(self):
        out = frame("solid")
        self.assertTrue(all(px == SOLID for px in out))

    def test_candycane_has_red_and_white_bands(self):
        out = frame("candycane", t=0.0)
        reds = sum(1 for r, g, b in out if r > 150 and g < 80)
        whites = sum(1 for r, g, b in out if r > 200 and g > 200 and b > 200)
        self.assertGreater(reds, 0)
        self.assertGreater(whites, 0)

    def test_candypulse_varies_brightness_over_time(self):
        a = mean_brightness(frame("candypulse", t=0.0))
        b = mean_brightness(frame("candypulse", t=1.4))
        self.assertNotAlmostEqual(a, b, places=1)

    def test_rainbow_spans_hues(self):
        out = frame("rainbow", t=0.0)
        self.assertNotEqual(out[0], out[n // 2] if (n := N) else out[0])
        self.assertGreater(len(set(out)), 5)

    def test_plasma_differs_by_port(self):
        self.assertNotEqual(frame("plasma", port=0), frame("plasma", port=1))

    def test_comets_has_bright_head(self):
        out = frame("comets", t=2.0)
        self.assertGreater(max(sum(px) for px in out), mean_brightness(out) * 3)

    def test_embers_uses_solid_tint(self):
        out = frame("embers")
        # average leans toward red channel of SOLID
        avg_r = sum(px[0] for px in out) / N
        avg_b = sum(px[2] for px in out) / N
        self.assertGreater(avg_r, avg_b)

    def test_fire_cooler_toward_tip(self):
        out = frame("fire", t=0.5)
        base = mean_brightness(out[:8])
        tip = mean_brightness(out[-8:])
        self.assertGreater(base, tip)

    def test_sparkle_spawns_with_seeded_rng(self):
        # seed 0 should eventually light something above dim base across frames
        import random

        from effects import fresh_fx, render_effect

        fx = fresh_fx()
        rng = random.Random(1)
        lit = False
        for t in range(40):
            out = render_effect("sparkle", N, t * 0.05, 1.0, 0, SOLID, fx=fx, rng=rng)
            if max(sum(px) for px in out) > 100:
                lit = True
                break
        self.assertTrue(lit)

    def test_twinkle_is_deterministic(self):
        self.assertEqual(frame("twinkle", t=1.0, seed=9), frame("twinkle", t=1.0, seed=99))

    def test_snow_can_spawn_flakes(self):
        import random

        from effects import fresh_fx, render_effect

        fx = fresh_fx()
        rng = random.Random(3)
        for t in range(30):
            render_effect("snow", N, t * 0.1, 1.2, 0, SOLID, fx=fx, rng=rng)
        self.assertGreater(len(fx["flakes"]), 0)

    def test_chase_brightest_moves_forward(self):
        i0 = brightest_index(frame("chase", t=0.0))
        i1 = brightest_index(frame("chase", t=0.5))
        self.assertNotEqual(i0, i1)

    def test_theater_lights_every_third(self):
        out = frame("theater", t=0.0)
        lit = [i for i, px in enumerate(out) if px == SOLID]
        self.assertTrue(all(i % 3 == 0 for i in lit))

    def test_meteor_scratch_advances(self):
        import random

        from effects import fresh_fx, render_effect

        fx = fresh_fx()
        rng = random.Random(7)
        fx["meteors"].append({"pos": 5.0, "speed": 2.0, "port": 0, "hue": 0.0})
        render_effect("meteor", N, 1.0, 1.0, 0, SOLID, fx=fx, rng=rng)
        self.assertGreater(fx["meteors"][0]["pos"], 5.0)

    def test_wipe_fills_partially(self):
        out = frame("wipe", t=0.5)
        lit = sum(1 for px in out if sum(px) > 0)
        self.assertGreater(lit, 0)
        self.assertLess(lit, N)

    def test_icicle_has_bright_pixels(self):
        out = frame("icicle", t=1.0)
        self.assertGreater(max(sum(px) for px in out), 50)

    def test_breathe_whole_strip_same(self):
        out = frame("breathe")
        self.assertTrue(all(px == out[0] for px in out))

    def test_alternate_ports_oppose(self):
        a = mean_brightness(frame("alternate", t=0.0, port=0))
        b = mean_brightness(frame("alternate", t=0.0, port=1))
        self.assertNotAlmostEqual(a, b, places=0)

    def test_mirror_symmetric_envelope(self):
        out = frame("mirror", t=0.0)
        # ends dimmer or equal vs center on average structure
        mid = sum(out[N // 2])
        end = sum(out[0])
        self.assertGreaterEqual(mid + 1, end)


if __name__ == "__main__":
    unittest.main()
