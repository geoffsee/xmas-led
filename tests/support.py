"""Shared helpers for effect unit tests."""

from __future__ import annotations

import random
import unittest

from effects import fresh_fx, render_effect

SOLID = (180, 28, 40)
N = 32
SPEED = 0.8


def frame(mode: str, *, t: float = 1.0, port: int = 0, n: int = N, seed: int = 0):
    return render_effect(
        mode,
        n,
        t,
        SPEED,
        port,
        SOLID,
        fx=fresh_fx(),
        rng=random.Random(seed),
    )


def assert_valid_frame(test: unittest.TestCase, out: list, n: int = N) -> None:
    test.assertEqual(len(out), n)
    for r, g, b in out:
        test.assertIsInstance(r, int)
        test.assertIsInstance(g, int)
        test.assertIsInstance(b, int)
        test.assertGreaterEqual(r, 0)
        test.assertLessEqual(r, 255)
        test.assertGreaterEqual(g, 0)
        test.assertLessEqual(g, 255)
        test.assertGreaterEqual(b, 0)
        test.assertLessEqual(b, 255)


def mean_brightness(out: list) -> float:
    return sum(r + g + b for r, g, b in out) / max(1, len(out) * 3)


def brightest_index(out: list) -> int:
    return max(range(len(out)), key=lambda i: sum(out[i]))
