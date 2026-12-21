"""Paired gestures. One unit is a beat in radio playback, a second in manual mode."""

import math
from functools import partial

from effects.helpers import ICE, WHITE, lerp_rgb, scale, smoothstep

GESTURES = {
    "lighttoss": "Light toss",
    "gravity": "Gravity",
    "collision": "Collision",
    "curtain": "Curtain reveal",
    "fountain": "Spark fountain",
    "freeze": "Freeze and release",
    "grandfinale": "Grand finale",
}


def gesture(mode, n, tt, s, port_idx, solid_rgb, fx, rng):
    tint = solid_rgb if max(solid_rgb) else ICE
    span = max(1, n - 1)
    # Keep a low, moving wash visible behind the soloist from across the street.
    out = (
        [
            scale(tint, 0.16 + 0.10 * math.cos(math.tau * (i / span - tt * 0.25 + port_idx * 0.5)))
            for i in range(n)
        ]
        if mode in ("lighttoss", "gravity", "collision", "fountain")
        else [(0, 0, 0)] * n
    )

    def light(center, width, color, power=1.0):
        lo = max(0, math.floor((center - width) * span))
        hi = min(n, math.ceil((center + width) * span) + 1)
        for i in range(lo, hi):
            gain = max(0, 1 - abs(i / span - center) / width)
            out[i] = lerp_rgb(out[i], color, gain * gain * power)

    u = tt % 4 / 4
    if mode == "lighttoss":
        # A decelerating launch hands off at the tips. Reverse on the return.
        for j in reversed(range(9)):
            t = tt - j * 0.055
            p = t % 2 - 1
            if (int(t // 2) % 2) ^ (p >= 0) == port_idx:
                light(1 - p * p, 0.16, WHITE if j == 0 else tint, 1 - j / 9)
    elif mode == "gravity":
        p = (u + 0.5 * port_idx) % 1
        light(0.94 * (1 - (2 * p - 1) ** 2), 0.22, tint)
        light(0.94 * (1 - (2 * p - 1) ** 2), 0.08, WHITE)
    elif mode == "collision":
        d = 0.5 * (1 - smoothstep(u * 2)) if u < 0.5 else 0.7 * (2 * u - 1)
        for sign in (-1, 1):
            light(0.5 + sign * d, 0.18, tint)
            light(0.5 + sign * d, 0.075, ICE)
            if u > 0.5:
                light(0.5 + sign * d * 0.5, 0.1, tint, 2 - 2 * u)
        light(0.5, 0.48, WHITE, max(0, 1 - abs(u - 0.5) * 12))
    elif mode == "fountain":
        for j in range(12):
            p = (tt / (1.5 + 0.1 * (j % 5)) + j * 0.618 + port_idx * 0.31) % 1
            y = 4 * p * (1 - p) * (0.35 + 0.64 * ((j * 7) % 12) / 11)
            light(y, 0.085, ICE if j % 3 == 0 else tint, 1 - p * p)
    else:
        v = tt % 8
        travel = tt
        if mode == "freeze":
            # Hold for a beat, then catch up smoothly.
            travel = tt - v + min(v, 5) + max(0, v - 6) * 1.5
        edge = smoothstep(min(v / 3, (8 - v) / 2))
        for i in range(n):
            x = i / span
            wave = 0.5 + 0.5 * math.cos(math.tau * (3 * x + (0.5 if port_idx else -0.5) * travel))
            if mode == "curtain":
                out[i] = scale(lerp_rgb(tint, ICE, wave**4), smoothstep((edge - x) * 10 + 0.6))
            elif mode == "freeze":
                out[i] = scale(lerp_rgb(tint, WHITE, wave**6), 0.12 + 0.88 * wave)
            else:
                rise = smoothstep(v / 5)
                burst = math.exp(-(((v - 6) / 0.36) ** 2))
                ripple = 0.5 + 0.5 * math.cos(math.tau * (5 * x + travel))
                base = scale(tint, 0.15 + 0.85 * rise * (0.4 + 0.6 * wave))
                base = lerp_rgb(base, ICE, ripple**5 * rise * (1 - smoothstep(v - 5)))
                out[i] = lerp_rgb(base, WHITE, burst)
        if mode == "curtain":
            light(edge, 0.08, WHITE)
        if mode == "freeze" and v >= 6:
            light((v - 6) * 0.6, 0.26, ICE)
    return out


RENDERERS = {mode: partial(gesture, mode) for mode in GESTURES}
