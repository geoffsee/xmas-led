"""A continuous shower of beads. All positions are functions of show time."""

import math
from random import Random

from effects.helpers import lerp_rgb, scale, smoothstep

_MINT = (36, 226, 153)
_PEARL = (239, 255, 248)
_PERIOD = 4.0


def _pattern(port):
    # Jitter regular releases so small clusters form without a dry spell.
    rng = Random(8251 + port)
    return tuple(
        (
            _PERIOD * (i + rng.random()) / 40,
            rng.uniform(1.05, 1.48),
            rng.randrange(5, 10),
            rng.uniform(0.42, 1.0),
        )
        for i in range(40)
    )


_PATTERNS = (_pattern(0), _pattern(1))


def rainstick(n, tt, s, port_idx, solid_rgb, fx, rng):
    phase = tt - 0.24 * port_idx
    span = n - 1
    beads = _PATTERNS[port_idx]
    out = [(0, 7, 5)] * n

    def glow(center, radius, color, strength):
        center *= span
        radius = max(1.4, radius * span)
        for i in range(max(0, math.ceil(center - radius)), min(n, int(center + radius) + 1)):
            weight = 1 - abs(i - center) / radius
            pixel = scale(color, strength * weight)
            r, g, b = out[i]
            out[i] = max(r, pixel[0]), max(g, pixel[1]), max(b, pixel[2])

    for release, flight, pegs, shine in beads:
        # Include drops still falling from the preceding cycle.
        age = (phase - release) % _PERIOD
        if age >= flight:
            # Two diminishing hops, then fade out at the foot of the cane.
            hop = (age - flight) / 0.12
            if hop < 2:
                u = hop % 1
                height = 0.046 * (1 if hop < 1 else 0.35)
                glow(0.04 + height * 4 * u * (1 - u), 0.022, _PEARL, (1 - hop / 2) * shine)
            continue
        step, u = divmod(age / flight * pegs, 1)
        # Slow at each peg and accelerate toward the next one.
        y = 1.0 - 0.96 * (step + u * (0.2 + 0.8 * u)) / pegs
        glint = max(0, 1 - 5 * min(u, 1 - u))
        power = shine * smoothstep(age / 0.06)
        glow(y + 0.018 * u, 0.036, _MINT, power * 0.55)
        glow(y, 0.015, lerp_rgb(_MINT, _PEARL, 0.35 + 0.65 * glint), power)

    return out
