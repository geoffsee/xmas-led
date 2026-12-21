"""Atmosphere / holiday ambience modes."""

from __future__ import annotations

import math

from effects.classic import chase, icicle, plasma
from effects.helpers import (
    GREEN,
    ICE,
    RED,
    SAPPHIRE,
    Rgb,
    clamp_rgb,
    hsv,
    lerp_rgb,
    scale,
    smoothstep,
)
from effects.rainstick import rainstick


def aurora(n, tt, s, port_idx, solid_rgb, fx, rng):
    offset = port_idx * 0.35
    out = []
    for i in range(n):
        x = i / max(1, n - 1)
        v = (math.sin(x * 5.0 + tt * 0.7 + offset) + 0.5 * math.sin(x * 11.0 - tt * 0.45)) / 1.5
        hue = 0.35 + 0.18 * v
        out.append(hsv(hue, 0.75, 0.35 + 0.55 * (0.5 + 0.5 * v)))
    return out


def candle(n, tt, s, port_idx, solid_rgb, fx, rng):
    flicker = 0.8 + 0.2 * math.sin(tt * 9.0 + port_idx * 1.3)
    flicker *= 0.92 + 0.08 * math.sin(tt * 17.0)
    out = []
    for i in range(n):
        height = i / max(1, n - 1)
        k = (0.35 + 0.65 * height) * flicker
        out.append(clamp_rgb(220 * k, 235 * k, 255 * k))
    return out


def frostbloom(n, tt, s, port_idx, solid_rgb, fx, rng):
    if rng.random() < 0.06 * s:
        fx.setdefault("blooms", []).append(
            {
                "i": rng.randrange(n),
                "life": 1.0,
                "port": port_idx,
                "rad": rng.uniform(3, 7),
            }
        )
    br, bg, bb = solid_rgb
    buf = [(max(0, br // 18), max(0, bg // 18), max(0, bb // 18))] * n
    alive = []
    for bl in fx.get("blooms", []):
        if bl["port"] != port_idx:
            alive.append(bl)
            continue
        bl["life"] -= 0.035 * s
        if bl["life"] <= 0:
            continue
        rad = bl["rad"] * bl["life"]
        center = bl["i"]
        for k in range(-int(rad) - 1, int(rad) + 2):
            j = center + k
            if 0 <= j < n:
                w = max(0.0, 1.0 - abs(k) / max(0.5, rad)) * bl["life"]
                pr, pg, pb = buf[j]
                buf[j] = (
                    min(255, pr + int(200 * w)),
                    min(255, pg + int(230 * w)),
                    min(255, pb + int(255 * w)),
                )
        alive.append(bl)
    fx["blooms"] = [b for b in alive if b["life"] > 0][-40:]
    return buf


def snowlock(n, tt, s, port_idx, solid_rgb, fx, rng):
    br, bg, bb = solid_rgb
    bucket = int(tt * 8)
    spawn_key = (bucket * 7919) % 1000
    if spawn_key < 80 * s and not any(
        f.get("bucket") == bucket and f.get("port") == port_idx for f in fx["flakes"]
    ):
        seed = (bucket * 1103515245 + 12345) & 0x7FFFFFFF
        fx["flakes"].append(
            {
                "pos": (seed % 1000) / 1000.0 * 6 - 2,
                "speed": 0.25 + ((seed >> 8) % 1000) / 1000.0 * 0.45,
                "port": port_idx,
                "bright": 0.55 + ((seed >> 16) % 1000) / 1000.0 * 0.45,
                "bucket": bucket,
            }
        )
    base = (max(0, br // 16), max(0, bg // 16), max(0, bb // 16))
    buf = [base] * n
    alive = []
    for fl in fx["flakes"]:
        if fl["port"] != port_idx:
            alive.append(fl)
            continue
        fl["pos"] += fl["speed"] * s * 0.7
        if fl["pos"] > n + 2:
            continue
        idx = int(fl["pos"])
        if 0 <= idx < n:
            v = fl["bright"]
            for k, w in ((-1, 0.35), (0, 1.0), (1, 0.35)):
                j = idx + k
                if 0 <= j < n:
                    pr, pg, pb = buf[j]
                    buf[j] = (
                        min(255, pr + int(235 * v * w)),
                        min(255, pg + int(240 * v * w)),
                        min(255, pb + int(255 * v * w)),
                    )
        alive.append(fl)
    fx["flakes"] = [fl for fl in alive if fl["pos"] <= n + 2][-60:]
    return buf


def iciclelock(n, tt, s, port_idx, solid_rgb, fx, rng):
    return icicle(n, tt, s, 0, solid_rgb, fx, rng)


def starfield(n, tt, s, port_idx, solid_rgb, fx, rng):
    br, bg, bb = solid_rgb
    out: list[Rgb] = []
    for i in range(n):
        height = i / max(1, n - 1)
        dens = 0.25 + 0.55 * height
        seed = math.sin(i * 91.7 + 3.1) * 43758.5453
        dens_r = seed - math.floor(seed)
        dim = 0.04
        if dens_r > dens:
            out.append((int(br * dim), int(bg * dim), int(bb * dim)))
            continue
        phase = tt * (0.8 + dens_r) + i * 0.2
        v = max(0.0, math.sin(phase)) ** 3.0
        k = dim + (1.0 - dim) * v
        out.append(clamp_rgb(230 * k, 235 * k, 255 * k))
    return out


def cometpair(n, tt, s, port_idx, solid_rgb, fx, rng):
    return chase(n, tt, s, 0, solid_rgb, fx, rng)


def meteorpair(n, tt, s, port_idx, solid_rgb, fx, rng):
    br, bg, bb = solid_rgb
    bucket = int(tt * 5)
    if (bucket * 7919) % 1000 < 45 * s and not any(
        m.get("bucket") == bucket and m.get("port") == port_idx for m in fx["meteors"]
    ):
        seed = (bucket * 1103515245 + 99991) & 0x7FFFFFFF
        fx["meteors"].append(
            {
                "pos": float((seed % 1000) / 1000.0 * n * 0.2 - 8),
                "speed": 1.6 + ((seed >> 8) % 1000) / 1000.0 * 1.6,
                "port": port_idx,
                "hue": ((seed >> 16) % 1000) / 1000.0 * 0.08,
                "bucket": bucket,
            }
        )
    buf = [(max(0, br // 28), max(0, bg // 28), max(0, bb // 28))] * n
    alive = []
    for m in fx["meteors"]:
        if m["port"] != port_idx:
            alive.append(m)
            continue
        m["pos"] += m["speed"] * s * 0.85
        if m["pos"] - 14 > n:
            continue
        head = m["pos"]
        for k in range(12):
            idx = int(head - k)
            if idx < 0 or idx >= n:
                continue
            fall = math.exp(-k * 0.32)
            tip = hsv(0.55 + m["hue"], 0.15, fall)
            pr, pg, pb = buf[idx]
            buf[idx] = (
                min(255, pr + int(br * fall * 0.55 + tip[0] * 0.7)),
                min(255, pg + int(bg * fall * 0.55 + tip[1] * 0.7)),
                min(255, pb + int(bb * fall * 0.45 + tip[2] * 0.85)),
            )
        alive.append(m)
    fx["meteors"] = [m for m in alive if m["pos"] - 14 <= n][-40:]
    return buf


def garlandsag(n, tt, s, port_idx, solid_rgb, fx, rng):
    out = []
    for i in range(n):
        x = i / max(1, n - 1)
        sag = 1.0 - 0.55 * (4.0 * x * (1.0 - x))
        pulse = 0.9 + 0.1 * math.sin(tt * 1.1 + port_idx)
        out.append(scale(solid_rgb, sag * pulse))
    return out


def colortide(n, tt, s, port_idx, solid_rgb, fx, rng):
    colors = (RED, GREEN, SAPPHIRE, ICE)
    span = len(colors)
    u = (tt * 0.15) % span
    i0 = int(u) % span
    i1 = (i0 + 1) % span
    frac = u - int(u)
    c = lerp_rgb(colors[i0], colors[i1], smoothstep(frac))
    return [c] * n


def ornament(n, tt, s, port_idx, solid_rgb, fx, rng):
    br, bg, bb = solid_rgb
    dim = (max(0, br // 16), max(0, bg // 16), max(0, bb // 16))
    out = [dim] * n
    for i in range(n):
        seed = math.sin(i * 53.3 + port_idx * 7.1) * 43758.5453
        dens = seed - math.floor(seed)
        if dens > 0.12:
            continue
        phase = tt * (2.0 + dens * 3.0) + dens * 40.0
        v = max(0.0, math.sin(phase)) ** 8.0
        if v < 0.05:
            continue
        out[i] = clamp_rgb(255 * v, 255 * v, 255 * v)
    return out


def rainbowhelix(n, tt, s, port_idx, solid_rgb, fx, rng):
    shift = tt * 0.12
    return [hsv((i / max(1, n)) + shift, 1.0, 1.0) for i in range(n)]


def plasmapair(n, tt, s, port_idx, solid_rgb, fx, rng):
    return plasma(n, tt, s, 0, solid_rgb, fx, rng)


RENDERERS = {
    "aurora": aurora,
    "candle": candle,
    "frostbloom": frostbloom,
    "snowlock": snowlock,
    "iciclelock": iciclelock,
    "starfield": starfield,
    "cometpair": cometpair,
    "meteorpair": meteorpair,
    "garlandsag": garlandsag,
    "colortide": colortide,
    "ornament": ornament,
    "rainbowhelix": rainbowhelix,
    "plasmapair": plasmapair,
    "rainstick": rainstick,
}
