"""Classic / existing strip modes."""

from __future__ import annotations

import colorsys
import math

from effects.helpers import (
    RED,
    WHITE,
    Rgb,
    candy_bands,
    clamp_rgb,
    hsv,
    scale,
    smoothstep,
)


def solid(n, tt, s, port_idx, solid_rgb, fx, rng):
    return [solid_rgb] * n


def candycane(n, tt, s, port_idx, solid_rgb, fx, rng):
    band = max(6.0, n / 10.0)
    return candy_bands(n, tt * 8.0, band)


def candypulse(n, tt, s, port_idx, solid_rgb, fx, rng):
    pulse = 0.5 + 0.5 * math.sin(tt * 1.15)
    band = max(6.0, n / 10.0) * (0.72 + 0.55 * pulse)
    bright = 0.70 + 0.30 * math.sin(tt * 1.15 + 0.6)
    return candy_bands(n, tt * 5.5, band, red=scale(RED, bright), white=scale(WHITE, bright))


def rainbow(n, tt, s, port_idx, solid_rgb, fx, rng):
    return [hsv((i / max(1, n)) + tt * 0.08, 1.0, 1.0) for i in range(n)]


def plasma(n, tt, s, port_idx, solid_rgb, fx, rng):
    out = []
    for i in range(n):
        x = i / max(1, n - 1)
        v = (
            math.sin(x * 6.0 + tt * 1.7)
            + math.sin(x * 11.0 - tt * 2.3 + port_idx)
            + math.sin((x + tt * 0.15) * 4.0)
        ) / 3.0
        hue = 0.55 + 0.22 * v + 0.08 * port_idx
        out.append(hsv(hue, 0.85, 0.35 + 0.65 * (0.5 + 0.5 * v)))
    return out


def comets(n, tt, s, port_idx, solid_rgb, fx, rng):
    buf = [(0, 0, 0)] * n
    for c in fx["comets"]:
        if c["port"] != port_idx:
            continue
        c["pos"] = (c["pos"] + c["speed"] * s * 0.55) % n
        head = c["pos"]
        for k in range(18):
            idx = int(head - k * math.copysign(1, c["speed"])) % n
            fall = math.exp(-k * 0.28)
            r, g, b = hsv(c["hue"] + tt * 0.02, 1.0, fall)
            pr, pg, pb = buf[idx]
            buf[idx] = (min(255, pr + r), min(255, pg + g), min(255, pb + b))
    return buf


def embers(n, tt, s, port_idx, solid_rgb, fx, rng):
    br, bg, bb = solid_rgb
    out = []
    for i in range(n):
        flicker = 0.55 + 0.45 * math.sin(tt * 9.0 + i * 0.37 + port_idx)
        flicker *= 0.7 + 0.3 * math.sin(tt * 3.1 - i * 0.11)
        heat = max(0.0, min(1.0, flicker))
        out.append(
            clamp_rgb(
                br * (0.4 + 0.6 * heat) + 255 * heat * 0.35,
                bg * (0.35 + 0.4 * heat) + 90 * heat,
                bb * (0.25 + 0.2 * heat),
            )
        )
    return out


def fire(n, tt, s, port_idx, solid_rgb, fx, rng):
    br, bg, bb = solid_rgb
    out = []
    for i in range(n):
        height = i / max(1, n - 1)
        noise = (
            math.sin(tt * 11.0 + i * 0.55 + port_idx)
            + math.sin(tt * 17.0 - i * 0.31)
            + math.sin((i * 0.2 - tt * 4.5) * 3.0)
        ) / 3.0
        heat = max(0.0, min(1.0, 0.45 + 0.55 * noise))
        heat *= 1.0 - height * 0.55
        out.append(
            clamp_rgb(
                br * (0.25 + 0.4 * heat) + 255 * heat * 0.85,
                bg * (0.2 + 0.25 * heat) + 140 * heat * heat,
                bb * (0.15 + 0.1 * heat) + 20 * heat,
            )
        )
    return out


def sparkle(n, tt, s, port_idx, solid_rgb, fx, rng):
    out = [
        (max(0, solid_rgb[0] // 14), max(0, solid_rgb[1] // 14), max(0, solid_rgb[2] // 14))
    ] * n
    if rng.random() < 0.35 * s:
        fx["sparks"].append({"i": rng.randrange(n), "life": 1.0, "port": port_idx})
    alive = []
    for sp in fx["sparks"]:
        if sp["port"] != port_idx:
            alive.append(sp)
            continue
        sp["life"] -= 0.08 * s
        if sp["life"] <= 0:
            continue
        i = sp["i"] % n
        v = sp["life"]
        out[i] = (
            min(255, out[i][0] + int(255 * v)),
            min(255, out[i][1] + int(255 * v)),
            min(255, out[i][2] + int(240 * v)),
        )
        alive.append(sp)
    fx["sparks"] = [sp for sp in alive if sp["life"] > 0][-80:]
    return out


def twinkle(n, tt, s, port_idx, solid_rgb, fx, rng):
    br, bg, bb = solid_rgb
    out: list[Rgb] = []
    for i in range(n):
        seed = math.sin(i * 127.1 + port_idx * 19.7) * 43758.5453
        dens = seed - math.floor(seed)
        dim = 0.05
        if dens > 0.58:
            out.append((int(br * dim), int(bg * dim), int(bb * dim)))
            continue
        rate = 0.55 + dens * 1.8
        phase = tt * rate * 2.0 + dens * 36.0 + i * 0.11
        v = max(0.0, math.sin(phase)) ** 2.4
        k = dim + (1.0 - dim) * v
        out.append((int(br * k), int(bg * k), int(bb * k)))
    return out


def snow(n, tt, s, port_idx, solid_rgb, fx, rng):
    br, bg, bb = solid_rgb
    if rng.random() < 0.08 * s:
        fx["flakes"].append(
            {
                "pos": rng.uniform(-2, 6),
                "speed": rng.uniform(0.25, 0.7),
                "port": port_idx,
                "bright": rng.uniform(0.55, 1.0),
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


def chase(n, tt, s, port_idx, solid_rgb, fx, rng):
    br, bg, bb = solid_rgb
    pos = (tt * 32.0 + port_idx * (n * 0.41)) % n
    out = [(max(0, br // 22), max(0, bg // 22), max(0, bb // 22))] * n
    for k in range(22):
        idx = int(pos - k) % n
        fall = math.exp(-k * 0.26)
        if k < 3:
            tip = 1.0 if k == 0 else fall
            out[idx] = (
                min(255, int(br * tip + (255 - br) * tip * 0.35)),
                min(255, int(bg * tip + (255 - bg) * tip * 0.25)),
                min(255, int(bb * tip)),
            )
        else:
            out[idx] = (
                min(255, int(br * fall)),
                min(255, int(bg * fall)),
                min(255, int(bb * fall)),
            )
    return out


def theater(n, tt, s, port_idx, solid_rgb, fx, rng):
    br, bg, bb = solid_rgb
    step = int(tt * 6.0) % 3
    out = []
    for i in range(n):
        if i % 3 == step:
            out.append((br, bg, bb))
        else:
            out.append((max(0, br // 18), max(0, bg // 18), max(0, bb // 18)))
    return out


def breathe(n, tt, s, port_idx, solid_rgb, fx, rng):
    br, bg, bb = solid_rgb
    env = 0.15 + 0.85 * (0.5 + 0.5 * math.sin(tt * 1.35 + port_idx * 0.4))
    return [(int(br * env), int(bg * env), int(bb * env))] * n


def meteor(n, tt, s, port_idx, solid_rgb, fx, rng):
    br, bg, bb = solid_rgb
    if rng.random() < 0.045 * s:
        fx["meteors"].append(
            {
                "pos": float(rng.uniform(-8, n * 0.2)),
                "speed": rng.uniform(1.6, 3.2),
                "port": port_idx,
                "hue": rng.random() * 0.08,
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


def wipe(n, tt, s, port_idx, solid_rgb, fx, rng):
    br, bg, bb = solid_rgb
    cycle = (tt * 0.35) % 2.0
    edge = cycle * n if cycle < 1.0 else (2.0 - cycle) * n
    out = []
    for i in range(n):
        if i <= edge:
            d = edge - i
            k = 1.0 if d > 2 else smoothstep(d / 2.0)
            out.append((int(br * k), int(bg * k), int(bb * k)))
        else:
            out.append((0, 0, 0))
    return out


def icicle(n, tt, s, port_idx, solid_rgb, fx, rng):
    br, bg, bb = solid_rgb
    out = [(max(0, br // 20), max(0, bg // 20), max(0, bb // 20))] * n
    for d in range(5):
        phase = tt * (0.55 + d * 0.08) + d * 1.7 + port_idx * 0.9
        u = phase % 1.0
        if u < 0.18:
            tip = int((u / 0.18) * 8)
            for k in range(tip):
                v = 1.0 - k / max(1, tip)
                out[k] = (
                    min(255, int(220 * v + br * 0.15)),
                    min(255, int(235 * v + bg * 0.15)),
                    min(255, int(255 * v + bb * 0.1)),
                )
        else:
            travel = (u - 0.18) / 0.82
            head = travel * (n + 10) - 4
            for k in range(10):
                idx = int(head - k)
                if idx < 0 or idx >= n:
                    continue
                fall = math.exp(-k * 0.35) * (1.0 - travel * 0.3)
                out[idx] = (
                    min(255, int(200 * fall + br * 0.2)),
                    min(255, int(220 * fall + bg * 0.2)),
                    min(255, int(255 * fall)),
                )
    return out


def alternate(n, tt, s, port_idx, solid_rgb, fx, rng):
    br, bg, bb = solid_rgb
    on = (int(tt * 1.1) % 2) == port_idx
    if on:
        env = 0.85 + 0.15 * math.sin(tt * 6.0)
        return [(int(br * env), int(bg * env), int(bb * env))] * n
    return [(max(0, br // 25), max(0, bg // 25), max(0, bb // 25))] * n


def mirror(n, tt, s, port_idx, solid_rgb, fx, rng):
    h, s_, _ = colorsys.rgb_to_hsv(
        solid_rgb[0] / 255, solid_rgb[1] / 255, solid_rgb[2] / 255
    )
    out = []
    for i in range(n):
        x = abs((i / max(1, n - 1)) * 2 - 1)
        wave = 0.5 + 0.5 * math.sin(tt * 2.4 + x * 8.0)
        v = (1.0 - x * 0.55) * wave
        out.append(hsv(h + 0.02 * math.sin(tt + i * 0.05), max(0.55, s_), v))
    return out


RENDERERS = {
    "solid": solid,
    "candycane": candycane,
    "candypulse": candypulse,
    "rainbow": rainbow,
    "plasma": plasma,
    "comets": comets,
    "embers": embers,
    "fire": fire,
    "sparkle": sparkle,
    "twinkle": twinkle,
    "snow": snow,
    "chase": chase,
    "theater": theater,
    "meteor": meteor,
    "wipe": wipe,
    "icicle": icicle,
    "breathe": breathe,
    "alternate": alternate,
    "mirror": mirror,
}
