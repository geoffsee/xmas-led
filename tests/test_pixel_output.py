"""Orange must stay out of both effect frames and final wire bytes."""

import itertools
import random
import unittest
from copy import deepcopy
from unittest.mock import patch

import artnet_pixel_test
import map_universes
import port2_test
import sacn_pixel_test
import web_ui
from effects import MODES, fresh_fx, render_effect
from pi import xmas_led_daemon
from pi.pixel_output import PaletteGuard, without_orange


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

    def test_guard_keeps_both_ports_and_overlays_in_one_palette(self):
        red, blue = (228, 24, 48), (34, 78, 232)
        green, white = (0, 120, 30), (244, 248, 255)
        for first, second in ((red, blue), (blue, red)):
            guard = PaletteGuard()
            single = [[first], [green, white]]
            self.assertEqual(guard.apply(single, 0), single)
            neutral = (sum(second) // 3,) * 3
            self.assertEqual(
                guard.apply([[second, first], [second]], 0.1),
                [[neutral, first], [neutral]],
            )
            self.assertEqual(guard.apply([[second], []], 1), [[neutral], []])
            self.assertEqual(guard.apply([[second], []], 2.2), [[second], []])

    def test_guard_stops_alternation_across_blackout_and_orange_filter(self):
        guard = PaletteGuard()
        off = [[(0, 0, 0)], [(0, 0, 0)]]
        self.assertEqual(
            guard.apply([[(200, 180, 0)], [(0, 0, 150)]], 0),
            [[(200, 180, 0)], [(50, 50, 50)]],
        )
        for i in range(1, 8):
            self.assertEqual(guard.apply(off, i - 0.75), off)
            self.assertEqual(guard.apply([[], [(0, 0, 9)]], i - 0.5), [[], [(3, 3, 3)]])
            self.assertEqual(guard.apply([[(9, 0, 0)], []], i), [[(9, 0, 0)], []])

    def test_preview_and_artnet_share_the_guarded_pair(self):
        state = deepcopy(web_ui._state)
        state.update(mode="solid", color_order="GRB", schedule_active=True, streaming=True)
        clock = [10.0]

        def advance(delay):
            clock[0] += delay
            if clock[0] > 11.6:
                raise StopIteration

        state["ports"]["1"].update(r=255, g=0, b=0, pixels=2, enabled=True)
        state["ports"]["2"].update(r=0, g=0, b=255, pixels=2, enabled=True)
        with (
            patch.object(web_ui, "_state", state),
            patch.object(web_ui, "_fx", deepcopy(web_ui._fx)),
            patch.object(web_ui, "_preview", {}),
            patch.object(web_ui, "_refresh_schedule", return_value=(True, True)),
            patch.object(web_ui.socket, "socket") as socket,
            patch.object(web_ui.time, "perf_counter", side_effect=lambda: clock[0]),
            patch.object(web_ui.time, "sleep", side_effect=advance),
        ):
            with self.assertRaises(StopIteration):
                web_ui.artnet_loop()
            self.assertEqual(web_ui._preview["frames"], ["503030" * 2, "1a1a1a" * 2])
            packets = socket.return_value.sendto.call_args_list
            self.assertEqual(packets[0].args[0][18:], bytes(6))
            self.assertEqual(packets[1].args[0][18:], bytes(6))
            self.assertEqual(packets[-2].args[0][18:], bytes.fromhex("305030" * 2))
            self.assertEqual(packets[-1].args[0][18:], bytes.fromhex("1a1a1a" * 2))
