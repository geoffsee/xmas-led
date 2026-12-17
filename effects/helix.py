"""Helix / candy-cane wrap motion modes."""

from __future__ import annotations

import math

from effects.helpers import (
    GREEN,
    RED,
    Rgb,
    candy_bands,
    clamp_rgb,
    lerp_rgb,
    ring_at,
)


def spiral(n, tt, s, port_idx, solid_rgb, fx, rng):
    band = max(10.0, n / 6.0)
    return candy_bands(n, tt * 6.0, band)


def doubleribbon(n, tt, s, port_idx, solid_rgb, fx, rng):
    out: list[Rgb] = [(8, 8, 8)] * n
    for i in range(n):
        a = (math.sin((i - tt * 10.0) * 0.35) + 1) * 0.5
        b = (math.sin((i - tt * 10.0) * 0.35 + math.pi) + 1) * 0.5
        out[i] = clamp_rgb(
            RED[0] * a + GREEN[0] * b,
            RED[1] * a + GREEN[1] * b,
            RED[2] * a + GREEN[2] * b,
        )
    return out


def climbring(n, tt, s, port_idx, solid_rgb, fx, rng):
    pos = (tt * 18.0) % (n + 12) - 4
    return ring_at(n, pos, solid_rgb)


def fallingring(n, tt, s, port_idx, solid_rgb, fx, rng):
    pos = n + 4 - ((tt * 18.0) % (n + 12))
    return ring_at(n, pos, solid_rgb)


def bounce(n, tt, s, port_idx, solid_rgb, fx, rng):
    cycle = (tt * 12.0) % (2 * max(1, n))
    pos = cycle if cycle <= n else (2 * n - cycle)
    return ring_at(n, pos, solid_rgb)


def stackedrings(n, tt, s, port_idx, solid_rgb, fx, rng):
    br, bg, bb = solid_rgb
    base = (max(0, br // 24), max(0, bg // 24), max(0, bb // 24))
    out = [base] * n
    spacing = max(12, n // 5)
    shift = (tt * 14.0) % spacing
    for base_pos in range(-spacing, n + spacing, spacing):
        pos = base_pos + shift
        for k in range(8):
            idx = int(pos) - k
            if 0 <= idx < n:
                fall = math.exp(-k * 0.32)
                out[idx] = clamp_rgb(br * fall, bg * fall, bb * fall)
    return out


def unfurl(n, tt, s, port_idx, solid_rgb, fx, rng):
    br, bg, bb = solid_rgb
    fill = (tt * 0.4) % 1.2
    edge = min(1.0, fill) * n
    out = []
    for i in range(n):
        if i <= edge:
            d = edge - i
            k = 1.0 if d > 2 else (d / 2.0) ** 2 * (3 - 2 * (d / 2.0))
            k = max(0.0, min(1.0, k))
            out.append((int(br * k), int(bg * k), int(bb * k)))
        else:
            out.append((0, 0, 0))
    return out


def drain(n, tt, s, port_idx, solid_rgb, fx, rng):
    br, bg, bb = solid_rgb
    u = (tt * 0.35) % 1.2
    if u < 0.15:
        return [solid_rgb] * n
    progress = min(1.0, (u - 0.15) / 0.85)
    keep = n * (1.0 - progress)
    out = []
    for i in range(n):
        if i < keep:
            d = keep - i
            k = 1.0 if d > 2 else max(0.0, min(1.0, (d / 2.0) ** 2 * (3 - 2 * (d / 2.0))))
            out.append((int(br * k), int(bg * k), int(bb * k)))
        else:
            out.append((0, 0, 0))
    return out


def tiplantern(n, tt, s, port_idx, solid_rgb, fx, rng):
    flicker = 0.85 + 0.15 * math.sin(tt * 7.0 + port_idx)
    out = []
    for i in range(n):
        height = i / max(1, n - 1)
        warm = 0.25 + 0.75 * (height ** 1.4)
        k = warm * flicker
        out.append(clamp_rgb(255 * k * 0.95, 140 * k * 0.7 + 40 * height, 30 * k * 0.35))
    return out


def peppermint(n, tt, s, port_idx, solid_rgb, fx, rng):
    pulse = 0.5 + 0.5 * math.sin(tt * 0.7)
    band = max(4.0, n / 10.0) * (1.35 - 0.7 * pulse)
    speed = 5.0 + 10.0 * pulse
    return candy_bands(n, tt * speed, band)


def candymelt(n, tt, s, port_idx, solid_rgb, fx, rng):
    melt = 0.5 + 0.5 * math.sin(tt * 0.55)
    bands = candy_bands(n, tt * 4.0, max(6.0, n / 10.0))
    return [lerp_rgb(bands[i], RED, melt * 0.85) for i in range(n)]


def dirreverse(n, tt, s, port_idx, solid_rgb, fx, rng):
    period = 8.0
    phase = (tt % period) / period
    vel = math.cos(phase * math.pi * 2)
    shift = math.sin(phase * math.pi * 2) * (n * 0.35)
    band = max(6.0, n / 10.0)
    return candy_bands(n, shift + tt * 0.5 * abs(vel), band)


RENDERERS = {
    "spiral": spiral,
    "doubleribbon": doubleribbon,
    "climbring": climbring,
    "fallingring": fallingring,
    "bounce": bounce,
    "stackedrings": stackedrings,
    "unfurl": unfurl,
    "drain": drain,
    "tiplantern": tiplantern,
    "peppermint": peppermint,
    "candymelt": candymelt,
    "dirreverse": dirreverse,
}
