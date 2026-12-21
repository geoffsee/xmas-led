"""Timed show sequences that cycle through phases."""

from __future__ import annotations

from effects.atmosphere import frostbloom, snowlock
from effects.duet import RENDERERS as DUETS
from effects.helpers import (
    RED,
    SAPPHIRE,
    WHITE,
    candy_bands,
    lerp_rgb,
    ring_at,
    scale,
    show_phase,
    smoothstep,
)
from effects.pair import palettelock


def duskintro(n, tt, s, port_idx, solid_rgb, fx, rng):
    u = show_phase(tt, 12.0)
    if u < 0.3:
        k = smoothstep(u / 0.3) * 0.25
        return [scale(SAPPHIRE, k)] * n
    bands = candy_bands(n, (tt - 12.0 * 0.3) * 6.0, max(6.0, n / 10.0))
    fade = smoothstep((u - 0.3) / 0.7)
    return [scale(bands[i], fade) for i in range(n)]


def spinup(n, tt, s, port_idx, solid_rgb, fx, rng):
    u = show_phase(tt, 18.0)
    band = max(6.0, n / 10.0)
    if u < 0.33:
        return candy_bands(n, tt * 8.0, band)
    if u < 0.66:
        direction = 1.0 if port_idx == 0 else -1.0
        return candy_bands(n, tt * 8.0 * direction, band)
    return candy_bands(n, tt * 8.0, band)


def climbbloom(n, tt, s, port_idx, solid_rgb, fx, rng):
    u = show_phase(tt, 14.0)
    if u < 0.45:
        return ring_at(n, (u / 0.45) * n, solid_rgb, width=12)
    if u < 0.55:
        flash = 1.0 - abs(u - 0.5) / 0.05
        return [lerp_rgb(solid_rgb, WHITE, flash)] * n
    return candy_bands(n, tt * 7.0, max(6.0, n / 10.0))


def palettetour(n, tt, s, port_idx, solid_rgb, fx, rng):
    return palettelock(n, tt, s, port_idx, solid_rgb, fx, rng)


def weatherpass(n, tt, s, port_idx, solid_rgb, fx, rng):
    u = show_phase(tt, 24.0)
    if u < 0.33:
        return snowlock(n, tt, s, port_idx, solid_rgb, fx, rng)
    if u < 0.66:
        return frostbloom(n, tt, s, port_idx, solid_rgb, fx, rng)
    return candy_bands(n, tt * 7.0, max(6.0, n / 10.0))


def dawnoutro(n, tt, s, port_idx, solid_rgb, fx, rng):
    u = show_phase(tt, 16.0)
    bands = candy_bands(n, tt * (8.0 * (1.0 - u)), max(6.0, n / 10.0))
    if u < 0.5:
        return [scale(bands[i], 1.0 - u * 0.4) for i in range(n)]
    final_color = lerp_rgb(RED, SAPPHIRE, (u - 0.5) / 0.5)
    fade = 1.0 - smoothstep((u - 0.5) / 0.5)
    return [scale(final_color, fade * 0.7)] * n


RENDERERS = {
    **DUETS,
    "duskintro": duskintro,
    "spinup": spinup,
    "climbbloom": climbbloom,
    "palettetour": palettetour,
    "weatherpass": weatherpass,
    "dawnoutro": dawnoutro,
}
