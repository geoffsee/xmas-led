"""Orange must stay out of both effect frames and final wire bytes."""

import itertools
import random
import unittest

import artnet_pixel_test
import map_universes
import port2_test
import sacn_pixel_test
import web_ui
from effects import MODES, fresh_fx, render_effect
from pi import xmas_led_daemon
from pi.pixel_output import without_orange


class PixelOutputTests(unittest.TestCase):
    def test_dim_and_bright_orange_and_near_boundaries(self):
        for rgb in [(2, 1, 0), (255, 254, 253), (255, 1, 0), (254, 175, 65), (220, 160, 40)]:
            r, _, b = rgb
            self.assertEqual(without_orange(*rgb), (r, b, b))
        for rgb in [
            (0, 0, 0),
            (255, 255, 255),
            (255, 255, 0),
            (255, 0, 0),
            (12, 33, 20),
            (90, 2, 80),
        ]:
            self.assertEqual(without_orange(*rgb), rgb)

    def test_output_after_overlays_in_every_channel_order(self):
        # A red/green crossfade can reintroduce orange after rendering.
        frame = [(192, 63, 0), (14, 93, 41), (0, 0, 0)]
        expected = [(192, 0, 0), (14, 93, 41), (0, 0, 0)]
        for order in itertools.permutations("RGB"):
            payload = bytes(c["RGB".index(k)] for c in expected for k in order)
            for module in (web_ui, xmas_led_daemon):
                self.assertEqual(module.rgb_bytes(frame, "".join(order)), payload)

    def test_all_modes_including_custom_solid(self):
        for mode in MODES:
            rng = random.Random(42)
            fx = fresh_fx()
            for i in range(24):
                frame = render_effect(mode, 40, i * 0.7, 1, i % 2, (255, 125, 0), fx, rng)
                self.assertFalse(any(r > g > b for r, g, b in frame), mode)

    def test_pixel_probes(self):
        for solid in (
            artnet_pixel_test.solid_rgb,
            sacn_pixel_test.solid_rgb,
            map_universes.solid,
            port2_test.solid,
        ):
            payload = solid(255, 128, 0)
            self.assertEqual(payload, bytes((255, 0, 0)) * (len(payload) // 3))
