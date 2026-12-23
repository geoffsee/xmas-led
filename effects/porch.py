"""Two helical poles. One cycle is eight seconds manually or one musical phrase."""

import math
from functools import lru_cache, partial

from effects.helpers import lerp_rgb, scale, smoothstep

WHITE = (235, 235, 235)
ICE = (106, 190, 255)
BLUE = (22, 65, 228)
MINT = (32, 228, 142)
RUBY = (228, 8, 14)

SCENES = {
    "fireflies": "Fireflies",
    "liquidtransfer": "Liquid transfer",
    "barbershop": "Barber shop",
    "crackers": "Christmas crackers",
    "cradle": "Newton’s cradle",
    "musicbox": "Music box",
    "snowball": "Snowball fight",
    "northernlights": "Northern lights",
    "dna": "DNA helix",
    "inversion": "Gravity inversion",
    "avalanche": "Avalanche",
    "portal": "The portal",
}
LABELS = {"porchtour": "Porch tour", **SCENES}
ORDER = tuple(SCENES)


@lru_cache(maxsize=32)
def geometry(n, turns, phase, reverse):
    # Signed turns describe winding as seen from the base. Phase is in revolutions.
    indices = reversed(range(n)) if reverse else range(n)
    heights = (i / max(1, n - 1) for i in indices)
    return tuple((z, (phase + turns * z) % 1) for z in heights)


def band(distance, width):
    return max(0, 1 - abs(distance) / width) ** 2


def wave(turns):
    return 0.5 + 0.5 * math.cos(math.tau * turns)


def render(mode, n, tt, s, port_idx, solid_rgb, fx, rng):
    u = tt % 8 / 8
    gain = 1
    if mode == "porchtour":
        mode = ORDER[int(tt // 8) % len(ORDER)]
        gain = smoothstep(min(u, 1 - u) * 16)
    p = port_idx
    sign = 1 - 2 * p
    config = fx.get("poles", {}).get(str(p + 1), {})
    points = geometry(
        n, config.get("turns", 30), config.get("phase", 0), config.get("reverse", False)
    )
    out = [(0, 0, 0)] * n

    def spot(z, width, color, power=1):
        # Limit particle work to the illuminated portion of the helix.
        center = (1 - z if config.get("reverse") else z) * (n - 1)
        radius = width * (n - 1)
        for i in range(max(0, int(center - radius)), min(n, int(center + radius) + 1)):
            k = power * band(points[i][0] - z, width)
            out[i] = lerp_rgb(out[i], color, k)

    if mode == "snowball":
        # A real gap between launch and landing lets the eye complete the arc.
        for j in reversed(range(9)):
            t = (u * 2 - j * 0.012) % 2
            v = t % 1
            if int(t) == p and v < 0.38:
                spot((v / 0.38) ** 1.6, 0.13, WHITE, 1 - j / 9)
            elif int(t) != p and v > 0.54:
                spot(max(0, 1 - ((v - 0.54) / 0.34) ** 2), 0.14, WHITE, 1 - j / 9)
        if int(2 * u) != p:
            age = (2 * u % 1 - 0.85) / 0.15
            if age > 0:
                for j in range(6):
                    spot(age * (0.25 + j * 0.12 - age * 0.55), 0.055, ICE, 1 - age)
    elif mode == "cradle":
        # One pendulum is parked while the other swings out and falls back.
        t = (4 * u + p) % 2
        height = math.sin(math.pi * min(t, 1)) ** 2
        spot(0.05 + 0.88 * height, 0.17, MINT, 0.42 + 0.58 * height)
        spot(0.05 + 0.88 * height, 0.075, WHITE)
        spot(0.05 + 1.8 * (t % 1), 0.09, WHITE, max(0, 1 - 4 * (t % 1)))
    elif mode == "fireflies":
        t = (u + 0.5 * p) % 1
        gather = smoothstep((t - 0.25) * 3) * smoothstep((0.92 - t) * 6)
        for j in range(10):
            pos = 0.08 + 0.84 * wave(3 * u + j * 0.38 + 0.18 * wave(u + j * 0.42))
            spot(
                pos * (1 - gather) + 0.96 * gather,
                0.055,
                MINT if j % 3 else WHITE,
                0.16 + 0.84 * wave(5 * u + j * 0.61),
            )
    elif mode == "musicbox":
        # A four-note ostinato with a delayed lower answer.
        for j in reversed(range(4)):
            t = 16 * u - p * 1.5
            note = (math.floor(t) - j) % 8
            key = (3, 2, 3, 1, 4, 3, 4, 2)[note] + (0 if p else 2)
            spot(key / 7, 0.12, WHITE if not j else MINT, math.exp(-0.85 * (j + t % 1)))
    elif mode == "crackers":
        v = (2 * u - 0.07 * p) % 1
        if v < 0.6:
            for side in (-1, 1):
                spot(0.5 + side * 0.47 * (1 - smoothstep(v / 0.48)), 0.18, RUBY)
            spot(0.5, 0.08, WHITE, smoothstep((v - 0.4) * 5))
        else:
            age = (v - 0.6) / 0.4
            for j in range(14):
                pos = 0.5 + (-1) ** j * (0.42 + j * 0.065) * age - 0.45 * age**2
                spot(pos, 0.085, WHITE if j % 3 else RUBY, (1 - age) ** 0.65)
    else:
        for i, (z, a) in enumerate(points):
            if mode == "portal":
                edge = smoothstep(u / 0.42) * (1 - smoothstep((u - 0.79) / 0.21))
                spin = wave(a - sign * (2 * u + 4 * u**2) - z * 0.45)
                glow = smoothstep((u - 0.52) * 5)
                color = lerp_rgb(BLUE, WHITE, max(glow, band(z - edge, 0.12)))
                k = smoothstep((edge - z) * 18 + 0.5) * (0.18 + 0.82 * max(glow, spin**3))
            elif mode == "barbershop":
                spin = math.sin(math.tau * u) * 0.7 + sign * (1 - math.cos(math.tau * u)) * 0.6
                stripe = wave(3 * z - a + spin)
                color = lerp_rgb(RUBY, WHITE, smoothstep(5 * stripe - 2))
                k = 0.32 + 0.65 * abs(2 * stripe - 1)
            elif mode == "liquidtransfer":
                level = 0.5 + sign * (
                    0.44 * math.cos(math.tau * u) + 0.035 * math.sin(10 * math.pi * u)
                )
                level += 0.035 * math.sin(math.tau * (a + 5 * u))
                color = lerp_rgb(MINT, WHITE, band(z - level, 0.09))
                k = smoothstep(22 * (level - z) + 0.7) * (0.26 + 0.7 * wave(z - level) ** 4)
            elif mode == "northernlights":
                veil = wave(a + 0.33 * math.sin(math.tau * (z + u)) + sign * u)
                color = lerp_rgb(MINT, BLUE, wave(z - 2 * u + p * 0.28))
                k = (0.1 + 0.9 * veil**2) * (0.2 + 0.8 * wave(z * 0.7 + u + 0.3 * p))
            elif mode == "dna":
                strand = wave(a - 1.6 * z + sign * 2 * u)
                color = ICE if strand > 0.5 else WHITE
                k = max(abs(2 * strand - 1) ** 4, 0.18 * wave(7 * z) ** 10)
            elif mode == "inversion":
                # Displacement reverses smoothly at the midpoint.
                offset = 1.15 * (1 - math.cos(math.tau * u))
                color = ICE if p else WHITE
                k = wave(4 * (z + offset) + 0.5 * p) ** 6
            elif mode == "avalanche":
                level = smoothstep(u / 0.72)
                drop = (max(0, u - 0.74) / 0.26) ** 2
                color = lerp_rgb(ICE, WHITE, wave(6 * z + 5 * drop))
                k = max(
                    0.65 * smoothstep((level - drop - z) * 30),
                    wave(8 * z + 11 * u + 0.5 * p) ** 16 * (1 - drop),
                )
            out[i] = scale(color, k)
    return out if gain == 1 else [scale(c, gain) for c in out]


RENDERERS = {name: partial(render, name) for name in LABELS}
