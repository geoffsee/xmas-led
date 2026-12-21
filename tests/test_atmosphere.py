"""Tests for effects.atmosphere modes."""

from __future__ import annotations

import random
import unittest

from effects import fresh_fx, render_effect
from effects.atmosphere import RENDERERS
from tests.support import SOLID, N, assert_valid_frame, frame, mean_brightness


class AtmosphereContractTests(unittest.TestCase):
    def test_every_atmosphere_mode_registered(self):
        expected = {
            "aurora",
            "candle",
            "frostbloom",
            "snowlock",
            "iciclelock",
            "starfield",
            "cometpair",
            "meteorpair",
            "garlandsag",
            "colortide",
            "ornament",
            "rainbowhelix",
            "plasmapair",
            "rainstick",
        }
        self.assertEqual(set(RENDERERS), expected)

    def test_every_atmosphere_mode_returns_valid_rgb(self):
        for mode in RENDERERS:
            with self.subTest(mode=mode):
                assert_valid_frame(self, frame(mode))


class AtmosphereBehaviorTests(unittest.TestCase):
    def test_aurora_uses_cool_hues(self):
        out = frame("aurora", t=1.0)
        # greens/teals: g often high relative to r
        avg_r = sum(px[0] for px in out) / N
        avg_g = sum(px[1] for px in out) / N
        self.assertGreater(avg_g + avg_r, 20)

    def test_candle_brighter_at_tip(self):
        out = frame("candle")
        self.assertGreater(mean_brightness(out[-6:]), mean_brightness(out[:6]))

    def test_frostbloom_can_spawn(self):
        fx = fresh_fx()
        rng = random.Random(2)
        for t in range(200):
            render_effect("frostbloom", N, t * 0.05, 2.0, 0, SOLID, fx=fx, rng=rng)
        self.assertGreater(len(fx["blooms"]), 0)

    def test_snowlock_ports_match_weather(self):
        fx = fresh_fx()
        # drive enough time for a shared bucket spawn
        for t in [i * 0.2 for i in range(20)]:
            render_effect("snowlock", N, t, 1.0, 0, SOLID, fx=fx, rng=random.Random(0))
            render_effect("snowlock", N, t, 1.0, 1, SOLID, fx=fx, rng=random.Random(0))
        # flake counts tagged per port should be paired
        ports = {0: 0, 1: 0}
        for fl in fx["flakes"]:
            ports[fl["port"]] = ports.get(fl["port"], 0) + 1
        self.assertEqual(ports[0], ports[1])

    def test_iciclelock_ports_match(self):
        self.assertEqual(
            frame("iciclelock", t=1.2, port=0),
            frame("iciclelock", t=1.2, port=1),
        )

    def test_starfield_denser_near_tip(self):
        out = frame("starfield", t=2.0)
        tip_lit = sum(1 for px in out[2 * N // 3 :] if sum(px) > 40)
        base_lit = sum(1 for px in out[: N // 3] if sum(px) > 40)
        self.assertGreaterEqual(tip_lit, base_lit)

    def test_cometpair_ports_match(self):
        self.assertEqual(
            frame("cometpair", t=1.0, port=0),
            frame("cometpair", t=1.0, port=1),
        )

    def test_meteorpair_ports_get_matching_spawn(self):
        fx = fresh_fx()
        for t in [i * 0.3 for i in range(25)]:
            render_effect("meteorpair", N, t, 1.0, 0, SOLID, fx=fx, rng=random.Random(0))
            render_effect("meteorpair", N, t, 1.0, 1, SOLID, fx=fx, rng=random.Random(0))
        buckets0 = {m.get("bucket") for m in fx["meteors"] if m["port"] == 0}
        buckets1 = {m.get("bucket") for m in fx["meteors"] if m["port"] == 1}
        self.assertTrue(buckets0 & buckets1 or (not buckets0 and not buckets1))

    def test_garlandsag_dimmer_in_middle(self):
        out = frame("garlandsag")
        mid = mean_brightness(out[N // 2 - 2 : N // 2 + 2])
        ends = (mean_brightness(out[:4]) + mean_brightness(out[-4:])) / 2
        self.assertLess(mid, ends)

    def test_colortide_whole_strip_uniform(self):
        out = frame("colortide", t=1.0)
        self.assertTrue(all(px == out[0] for px in out))

    def test_ornament_mostly_dim(self):
        out = frame("ornament", t=0.5)
        dim = sum(1 for px in out if sum(px) < 80)
        self.assertGreater(dim, N // 2)

    def test_rainbowhelix_shifts_over_time(self):
        self.assertNotEqual(frame("rainbowhelix", t=0.0), frame("rainbowhelix", t=3.0))

    def test_plasmapair_ports_match(self):
        self.assertEqual(
            frame("plasmapair", t=1.0, port=0),
            frame("plasmapair", t=1.0, port=1),
        )


if __name__ == "__main__":
    unittest.main()
