"""Two-pole paired modes for side-by-side candy canes."""

from __future__ import annotations

import math

from effects.classic import twinkle, wipe
from effects.helpers import (
    GREEN,
    ICE,
    RED,
    SAPPHIRE,
    WHITE,
    candy_bands,
    lerp_rgb,
    ring_at,
    scale,
    smoothstep,
)


def twins(n, tt, s, port_idx, solid_rgb, fx, rng):
    band = max(6.0, n / 10.0)
    return candy_bands(n, tt * 8.0, band)


def counterrotate(n, tt, s, port_idx, solid_rgb, fx, rng):
    band = max(6.0, n / 10.0)
    direction = 1.0 if port_idx == 0 else -1.0
    return candy_bands(n, tt * 8.0 * direction, band)


def halfoffset(n, tt, s, port_idx, solid_rgb, fx, rng):
    band = max(6.0, n / 10.0)
    shift = tt * 8.0 + (band if port_idx else 0.0)
    return candy_bands(n, shift, band)


def echo(n, tt, s, port_idx, solid_rgb, fx, rng):
    delay = 0.35 if port_idx else 0.0
    band = max(6.0, n / 10.0)
    return candy_bands(n, (tt - delay) * 8.0, band)


def sharedclimb(n, tt, s, port_idx, solid_rgb, fx, rng):
    span = n + 16
    pos = (tt * 16.0) % span - 4
    out = ring_at(n, pos, solid_rgb, width=12)
    if pos > n - 8:
        flash = smoothstep((pos - (n - 8)) / 8.0)
        out = [lerp_rgb(out[i], WHITE, flash * 0.85) for i in range(n)]
    return out


def sharedfall(n, tt, s, port_idx, solid_rgb, fx, rng):
    span = n + 16
    pos = n + 4 - ((tt * 16.0) % span)
    return ring_at(n, pos, solid_rgb, width=12)


def seesaw(n, tt, s, port_idx, solid_rgb, fx, rng):
    wave = math.sin(tt * 1.2)
    if port_idx == 0:
        env = 0.35 + 0.65 * (0.5 + 0.5 * wave)
    else:
        env = 0.35 + 0.65 * (0.5 + 0.5 * -wave)
    return [scale(solid_rgb, env)] * n


def colorswap(n, tt, s, port_idx, solid_rgb, fx, rng):
    swap = (int(tt * 0.45) % 2) == 1
    if port_idx == 0:
        color = GREEN if swap else RED
    else:
        color = RED if swap else GREEN
    return [color] * n


def palettelock(n, tt, s, port_idx, solid_rgb, fx, rng):
    palettes = ((RED, WHITE), (RED, GREEN), (SAPPHIRE, WHITE), (ICE, WHITE))
    idx = int(tt * 0.12) % len(palettes)
    a, b = palettes[idx]
    band = max(6.0, n / 10.0)
    return candy_bands(n, tt * 7.0, band, red=a, white=b)


def braid(n, tt, s, port_idx, solid_rgb, fx, rng):
    cycle = (tt * 2.2) % 2.0
    active = 0 if cycle < 1.0 else 1
    br, bg, bb = solid_rgb
    dim = (max(0, br // 12), max(0, bg // 12), max(0, bb // 12))
    if port_idx != active:
        return [dim] * n
    local = cycle % 1.0
    return ring_at(n, local * n, solid_rgb, width=14)


def mirrorwind(n, tt, s, port_idx, solid_rgb, fx, rng):
    band = max(6.0, n / 10.0)
    direction = 1.0 if port_idx == 0 else -1.0
    return candy_bands(n, tt * 9.0 * direction, band, red=RED, white=ICE)


def jointwipe(n, tt, s, port_idx, solid_rgb, fx, rng):
    return wipe(n, tt, s, 0, solid_rgb, fx, rng)


def jointbreathe(n, tt, s, port_idx, solid_rgb, fx, rng):
    br, bg, bb = solid_rgb
    env = 0.15 + 0.85 * (0.5 + 0.5 * math.sin(tt * 1.35))
    return [(int(br * env), int(bg * env), int(bb * env))] * n


def jointtwinkle(n, tt, s, port_idx, solid_rgb, fx, rng):
    return twinkle(n, tt, s, 0, solid_rgb, fx, rng)


def marching(n, tt, s, port_idx, solid_rgb, fx, rng):
    br, bg, bb = solid_rgb
    step = int(tt * 5.0)
    group = 4
    out = []
    for i in range(n):
        on = ((i + step) // group) % 2 == 0
        if on:
            out.append((br, bg, bb))
        else:
            out.append((max(0, br // 20), max(0, bg // 20), max(0, bb // 20)))
    return out


RENDERERS = {
    "twins": twins,
    "counterrotate": counterrotate,
    "halfoffset": halfoffset,
    "echo": echo,
    "sharedclimb": sharedclimb,
    "sharedfall": sharedfall,
    "seesaw": seesaw,
    "colorswap": colorswap,
    "palettelock": palettelock,
    "braid": braid,
    "mirrorwind": mirrorwind,
    "jointwipe": jointwipe,
    "jointbreathe": jointbreathe,
    "jointtwinkle": jointtwinkle,
    "marching": marching,
}
