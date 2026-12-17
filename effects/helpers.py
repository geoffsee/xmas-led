"""Shared RGB helpers and scratch state for effect renderers."""

from __future__ import annotations

import colorsys
import math

Rgb = tuple[int, int, int]

RED: Rgb = (220, 28, 34)
WHITE: Rgb = (245, 245, 240)
GREEN: Rgb = (20, 120, 55)
SAPPHIRE: Rgb = (45, 110, 240)
ICE: Rgb = (180, 220, 255)


def fresh_fx() -> dict:
    """Isolated scratch state for one render session / test."""
    return {
        "sparks": [],
        "embers": [],
        "meteors": [],
        "flakes": [],
        "blooms": [],
        "comets": [
            {"pos": 0.0, "speed": 1.8, "hue": 0.0, "port": 0},
            {"pos": 80.0, "speed": -2.2, "hue": 0.55, "port": 0},
            {"pos": 40.0, "speed": 2.5, "hue": 0.12, "port": 1},
            {"pos": 120.0, "speed": -1.6, "hue": 0.72, "port": 1},
        ],
    }


def hsv(h: float, s: float, v: float) -> Rgb:
    r, g, b = colorsys.hsv_to_rgb(h % 1.0, max(0.0, min(1.0, s)), max(0.0, min(1.0, v)))
    return int(r * 255), int(g * 255), int(b * 255)


def smoothstep(t: float) -> float:
    t = max(0.0, min(1.0, t))
    return t * t * (3.0 - 2.0 * t)


def lerp_rgb(a: Rgb, b: Rgb, t: float) -> Rgb:
    t = max(0.0, min(1.0, t))
    return (
        int(a[0] + (b[0] - a[0]) * t),
        int(a[1] + (b[1] - a[1]) * t),
        int(a[2] + (b[2] - a[2]) * t),
    )


def clamp_rgb(r: float, g: float, b: float) -> Rgb:
    return (
        max(0, min(255, int(r))),
        max(0, min(255, int(g))),
        max(0, min(255, int(b))),
    )


def scale(c: Rgb, k: float) -> Rgb:
    return clamp_rgb(c[0] * k, c[1] * k, c[2] * k)


def candy_bands(
    n: int,
    shift: float,
    band: float,
    edge: float = 2.25,
    red: Rgb = RED,
    white: Rgb = WHITE,
) -> list[Rgb]:
    period = max(2.0, band * 2.0)
    out: list[Rgb] = []
    for i in range(n):
        x = (i - shift) % period
        if x < band:
            if band - x < edge:
                out.append(lerp_rgb(red, white, smoothstep(1.0 - (band - x) / edge)))
            elif x < edge:
                out.append(lerp_rgb(red, white, smoothstep(1.0 - x / edge)))
            else:
                out.append(red)
        else:
            y = x - band
            if band - y < edge:
                out.append(lerp_rgb(white, red, smoothstep(1.0 - (band - y) / edge)))
            elif y < edge:
                out.append(lerp_rgb(white, red, smoothstep(1.0 - y / edge)))
            else:
                out.append(white)
    return out


def ring_at(n: int, pos: float, solid: Rgb, width: int = 10) -> list[Rgb]:
    br, bg, bb = solid
    base = (max(0, br // 22), max(0, bg // 22), max(0, bb // 22))
    out = [base] * n
    for k in range(width):
        idx = int(pos) - k
        if idx < 0 or idx >= n:
            continue
        fall = math.exp(-k * 0.28)
        out[idx] = clamp_rgb(br * fall + 40 * fall, bg * fall + 30 * fall, bb * fall)
    return out


def show_phase(tt: float, period: float) -> float:
    return (tt % period) / period
