"""Tests for arrangement.py."""

from __future__ import annotations

import unittest

from arrangement import (
    arrangement_length,
    normalize_clips,
    playhead_time,
    resolve_clip,
)

MODES = frozenset({"candycane", "aurora", "counterrotate", "solid"})


def clip(mode: str, start: float, duration: float, cid: str | None = None) -> dict:
    return {
        "id": cid or f"{mode}-{start}",
        "mode": mode,
        "start": start,
        "duration": duration,
    }


class ArrangementLengthTests(unittest.TestCase):
    def test_empty(self):
        self.assertEqual(arrangement_length([]), 0.0)

    def test_max_end(self):
        clips = [clip("candycane", 0, 30), clip("aurora", 40, 20)]
        self.assertEqual(arrangement_length(clips), 60.0)


class NormalizeClipsTests(unittest.TestCase):
    def test_drops_unknown_modes(self):
        out = normalize_clips(
            [clip("candycane", 0, 10), clip("police", 10, 10)],
            allowed_modes=MODES,
        )
        self.assertEqual([c["mode"] for c in out], ["candycane"])

    def test_clamps_duration_and_start(self):
        out = normalize_clips(
            [{"id": "a", "mode": "solid", "start": -5, "duration": 0.2}],
            allowed_modes=MODES,
            min_duration=1.0,
        )
        self.assertEqual(out[0]["start"], 0.0)
        self.assertEqual(out[0]["duration"], 1.0)

    def test_rejects_overlaps_keeps_earlier(self):
        out = normalize_clips(
            [
                clip("candycane", 0, 30, "a"),
                clip("aurora", 20, 30, "b"),
                clip("solid", 60, 10, "c"),
            ],
            allowed_modes=MODES,
        )
        self.assertEqual([c["id"] for c in out], ["a", "c"])

    def test_same_time_on_different_ports_ok(self):
        out = normalize_clips(
            [
                {**clip("candycane", 0, 30, "a"), "port": "1"},
                {**clip("aurora", 0, 30, "b"), "port": "2"},
            ],
            allowed_modes=MODES,
        )
        self.assertEqual({c["id"] for c in out}, {"a", "b"})

    def test_missing_port_defaults_to_one(self):
        out = normalize_clips([clip("solid", 0, 10, "a")], allowed_modes=MODES)
        self.assertEqual(out[0]["port"], "1")

    def test_touching_edges_ok(self):
        out = normalize_clips(
            [clip("candycane", 0, 30, "a"), clip("aurora", 30, 20, "b")],
            allowed_modes=MODES,
        )
        self.assertEqual(len(out), 2)

    def test_keeps_musical_speed_and_color(self):
        out = normalize_clips(
            [
                {
                    "id": "a",
                    "mode": "solid",
                    "start": 0,
                    "duration": 8,
                    "speed": 1.2,
                    "color": [180, 40, 28],
                }
            ],
            allowed_modes=MODES,
        )
        self.assertEqual(out[0]["speed"], 1.2)
        self.assertEqual(out[0]["color"], [180, 40, 28])

    def test_sorts_by_start(self):
        out = normalize_clips(
            [clip("aurora", 40, 10, "b"), clip("candycane", 0, 10, "a")],
            allowed_modes=MODES,
        )
        self.assertEqual([c["id"] for c in out], ["a", "b"])


class ResolveClipTests(unittest.TestCase):
    def setUp(self):
        self.clips = [
            clip("candycane", 0, 30, "a"),
            clip("aurora", 30, 20, "b"),
        ]

    def test_empty(self):
        self.assertIsNone(resolve_clip([], 0.0))

    def test_boundaries(self):
        self.assertEqual(resolve_clip(self.clips, 0.0)["id"], "a")
        self.assertEqual(resolve_clip(self.clips, 29.9)["id"], "a")
        self.assertEqual(resolve_clip(self.clips, 30.0)["id"], "b")
        self.assertEqual(resolve_clip(self.clips, 49.9)["id"], "b")

    def test_loop_wrap(self):
        self.assertEqual(resolve_clip(self.clips, 50.0, loop=True)["id"], "a")
        self.assertEqual(resolve_clip(self.clips, 80.0, loop=True)["id"], "b")

    def test_no_loop_past_end(self):
        self.assertIsNone(resolve_clip(self.clips, 50.0, loop=False))
        self.assertIsNone(resolve_clip(self.clips, 100.0, loop=False))

    def test_resolve_is_per_port(self):
        clips = [
            {**clip("candycane", 0, 30, "a"), "port": "1"},
            {**clip("aurora", 0, 30, "b"), "port": "2"},
        ]
        self.assertEqual(resolve_clip(clips, 10, port="1")["id"], "a")
        self.assertEqual(resolve_clip(clips, 10, port="2")["id"], "b")

    def test_gap_returns_none(self):
        clips = [clip("candycane", 0, 10), clip("aurora", 20, 10)]
        self.assertIsNone(resolve_clip(clips, 15.0, loop=False))


class PlayheadTimeTests(unittest.TestCase):
    def test_paused_uses_offset(self):
        self.assertEqual(
            playhead_time(
                playing=False, t0=100.0, offset=12.5, now=200.0, length=60.0, loop=True
            ),
            12.5,
        )

    def test_playing_advances(self):
        self.assertEqual(
            playhead_time(
                playing=True, t0=100.0, offset=5.0, now=110.0, length=60.0, loop=True
            ),
            15.0,
        )

    def test_playing_loops(self):
        self.assertEqual(
            playhead_time(
                playing=True, t0=0.0, offset=0.0, now=65.0, length=60.0, loop=True
            ),
            5.0,
        )

    def test_playing_clamps_without_loop(self):
        self.assertEqual(
            playhead_time(
                playing=True, t0=0.0, offset=0.0, now=100.0, length=60.0, loop=False
            ),
            60.0,
        )


if __name__ == "__main__":
    unittest.main()
