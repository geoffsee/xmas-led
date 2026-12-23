"""Registry / package-level contracts."""

from __future__ import annotations

import unittest

from effects import (
    MODE_LABELS,
    MODE_META,
    MODES,
    RENDERERS,
    atmosphere,
    classic,
    helix,
    pair,
    porch,
    render_effect,
    shows,
)
from tests.support import assert_valid_frame, frame


class RegistryTests(unittest.TestCase):
    def test_modes_match_meta(self):
        self.assertEqual(list(MODES), [m for m, _ in MODE_META])
        self.assertEqual(set(MODE_LABELS), set(MODES))

    def test_renderers_cover_all_modes(self):
        self.assertEqual(set(RENDERERS), set(MODES))

    def test_category_union_matches_modes(self):
        union = set()
        for mod in (classic, helix, pair, atmosphere, porch, shows):
            union |= set(mod.RENDERERS)
        self.assertEqual(union, set(MODES))

    def test_no_duplicate_mode_ids_across_categories(self):
        seen = {}
        for name, mod in (
            ("classic", classic),
            ("helix", helix),
            ("pair", pair),
            ("porch", porch),
            ("atmosphere", atmosphere),
            ("shows", shows),
        ):
            for mode in mod.RENDERERS:
                self.assertNotIn(mode, seen, f"{mode} in {seen.get(mode)} and {name}")
                seen[mode] = name

    def test_every_mode_renders_valid_frame(self):
        for mode in MODES:
            with self.subTest(mode=mode):
                assert_valid_frame(self, frame(mode, t=1.0))
                assert_valid_frame(self, frame(mode, t=5.0, port=1))

    def test_empty_strip(self):
        self.assertEqual(render_effect("solid", 0, 0.0, 1.0, 0, (1, 2, 3)), [])

    def test_unknown_mode_falls_back_to_solid(self):
        out = render_effect("not-a-mode", 8, 0.0, 1.0, 0, (9, 7, 8))
        self.assertEqual(out, [(9, 7, 8)] * 8)


if __name__ == "__main__":
    unittest.main()
