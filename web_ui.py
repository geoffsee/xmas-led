#!/usr/bin/env python3
"""xmas-led: Art-Net web UI + solar dusk→dawn schedule in one process."""

from __future__ import annotations

import argparse
import colorsys
import json
import math
import random
import socket
import struct
import threading
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

from sun import lighting_window

TARGET_IP = "192.168.1.50"
ARTNET_PORT = 6454
HTTP_HOST = "0.0.0.0"
HTTP_PORT = 8069
PIXELS = 150
REFRESH_HZ = 60

MODES = (
    "solid",
    "candycane",
    "candypulse",
    "rainbow",
    "plasma",
    "comets",
    "embers",
    "fire",
    "sparkle",
    "twinkle",
    "snow",
    "chase",
    "theater",
    "meteor",
    "wipe",
    "icicle",
    "breathe",
    "alternate",
    "mirror",
)

_state_lock = threading.Lock()
_state = {
    "target_ip": TARGET_IP,
    "pixels": PIXELS,
    "color_order": "GRB",
    "mode": "candycane",
    "speed": 0.8,
    "ports": {
        "1": {"universe": 0, "pixels": 150, "r": 180, "g": 40, "b": 28, "enabled": True},
        "2": {"universe": 1, "pixels": 150, "r": 20, "g": 90, "b": 55, "enabled": True},
    },
    "streaming": True,
    "schedule_enabled": True,
    "force_on": False,
    "schedule_active": True,
    "schedule_on": "",
    "schedule_off": "",
    "last_send_ok": True,
    "last_error": "",
    "effect_name": "candycane",
}

_schedule = {
    "latitude": 40.7128,
    "longitude": -74.006,
    "timezone": "America/New_York",
    "on_offset_minutes": -20.0,
    "off_offset_minutes": 20.0,
}

# Per-effect scratch (artnet thread only)
_fx = {
    "t0": time.perf_counter(),
    "sparks": [],
    "embers": [],
    "meteors": [],
    "flakes": [],
    # Extra black Art-Net frames for orphan universes (LeDMX holds last frame).
    "hard_blackout_frames": 0,
    "comets": [
        {"pos": 0.0, "speed": 1.8, "hue": 0.0, "port": 0},
        {"pos": 80.0, "speed": -2.2, "hue": 0.55, "port": 0},
        {"pos": 40.0, "speed": 2.5, "hue": 0.12, "port": 1},
        {"pos": 120.0, "speed": -1.6, "hue": 0.72, "port": 1},
    ],
}


def encode_color(r: int, g: int, b: int, order: str) -> tuple[int, int, int]:
    order = order.upper()
    mapping = {
        "RGB": (r, g, b),
        "GRB": (g, r, b),
        "BRG": (b, r, g),
        "GBR": (g, b, r),
        "BGR": (b, g, r),
        "RBG": (r, b, g),
    }
    return mapping.get(order, (r, g, b))


def build_artdmx(universe: int, data: bytes) -> bytes:
    length = len(data)
    if length % 2:
        data = data + b"\x00"
        length += 1
    return (
        b"Art-Net\x00"
        + struct.pack("<H", 0x5000)
        + b"\x00\x0e"
        + b"\x00\x00"
        + struct.pack("<H", universe)
        + struct.pack(">H", length)
        + data
    )


def rgb_bytes(pixels: list[tuple[int, int, int]], order: str) -> bytes:
    out = bytearray(len(pixels) * 3)
    for i, (r, g, b) in enumerate(pixels):
        c0, c1, c2 = encode_color(
            max(0, min(255, int(r))),
            max(0, min(255, int(g))),
            max(0, min(255, int(b))),
            order,
        )
        j = i * 3
        out[j] = c0
        out[j + 1] = c1
        out[j + 2] = c2
    return bytes(out)


def hsv(h: float, s: float, v: float) -> tuple[int, int, int]:
    r, g, b = colorsys.hsv_to_rgb(h % 1.0, max(0.0, min(1.0, s)), max(0.0, min(1.0, v)))
    return int(r * 255), int(g * 255), int(b * 255)


def port_pixel_count(port: dict, default: int) -> int:
    """Per-port length, falling back to the shared default (1..170)."""
    raw = port.get("pixels", default)
    try:
        n = int(raw)
    except (TypeError, ValueError):
        n = default
    return max(1, min(170, n))


def _smoothstep(t: float) -> float:
    t = max(0.0, min(1.0, t))
    return t * t * (3.0 - 2.0 * t)


def _lerp_rgb(
    a: tuple[int, int, int], b: tuple[int, int, int], t: float
) -> tuple[int, int, int]:
    t = max(0.0, min(1.0, t))
    return (
        int(a[0] + (b[0] - a[0]) * t),
        int(a[1] + (b[1] - a[1]) * t),
        int(a[2] + (b[2] - a[2]) * t),
    )


def render_effect(
    mode: str,
    n: int,
    t: float,
    speed: float,
    port_idx: int,
    solid: tuple[int, int, int],
) -> list[tuple[int, int, int]]:
    s = max(0.15, float(speed))
    tt = t * s

    if mode == "solid":
        return [solid] * n

    if mode == "candycane":
        # Classic red/white bands with feathered edges + continuous (float) scroll.
        # Integer pixel jumps looked choppy on a PVC helix; blend ~2px at each boundary.
        band = max(6.0, n / 10.0)  # ~15px bands on a 150px strip
        edge = 2.25  # feather width in pixels
        period = band * 2.0
        # ~8 px/sec at speed=1 — slow twirl reads smoother than a fast snap-scroll
        shift = tt * 8.0
        red = (220, 28, 34)
        white = (245, 245, 240)
        out = []
        for i in range(n):
            # position within red|white cycle
            x = (i - shift) % period
            # distance into the cycle: 0..band = red, band..2band = white
            if x < band:
                # red segment; feather into white at both edges
                if band - x < edge:
                    out.append(_lerp_rgb(red, white, _smoothstep(1.0 - (band - x) / edge)))
                elif x < edge:
                    out.append(_lerp_rgb(red, white, _smoothstep(1.0 - x / edge)))
                else:
                    out.append(red)
            else:
                y = x - band
                if band - y < edge:
                    out.append(_lerp_rgb(white, red, _smoothstep(1.0 - (band - y) / edge)))
                elif y < edge:
                    out.append(_lerp_rgb(white, red, _smoothstep(1.0 - y / edge)))
                else:
                    out.append(white)
        return out

    if mode == "rainbow":
        return [hsv((i / n) + tt * 0.08, 1.0, 1.0) for i in range(n)]

    if mode == "plasma":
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

    if mode == "comets":
        buf = [(0, 0, 0)] * n
        # mutate comet positions slowly via shared _fx (caller holds no lock on _fx)
        for c in _fx["comets"]:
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

    if mode == "embers":
        # soft fire / coal bed using port solid as base tint
        br, bg, bb = solid
        out = []
        for i in range(n):
            flicker = 0.55 + 0.45 * math.sin(tt * 9.0 + i * 0.37 + port_idx)
            flicker *= 0.7 + 0.3 * math.sin(tt * 3.1 - i * 0.11)
            heat = max(0.0, min(1.0, flicker))
            # blend toward orange-white as heat rises
            r = br * (0.4 + 0.6 * heat) + 255 * heat * 0.35
            g = bg * (0.35 + 0.4 * heat) + 90 * heat
            b = bb * (0.25 + 0.2 * heat)
            out.append((r, g, b))
        return out

    if mode == "sparkle":
        out = [(max(0, solid[0] // 14), max(0, solid[1] // 14), max(0, solid[2] // 14))] * n
        # sparse glitter
        if random.random() < 0.35 * s:
            _fx["sparks"].append({"i": random.randrange(n), "life": 1.0, "port": port_idx})
        alive = []
        for sp in _fx["sparks"]:
            if sp["port"] != port_idx:
                alive.append(sp)
                continue
            sp["life"] -= 0.08 * s
            if sp["life"] <= 0:
                continue
            i = sp["i"]
            v = sp["life"]
            out[i] = (
                min(255, out[i][0] + int(255 * v)),
                min(255, out[i][1] + int(255 * v)),
                min(255, out[i][2] + int(240 * v)),
            )
            alive.append(sp)
        _fx["sparks"] = [sp for sp in alive if sp["life"] > 0][-80:]
        return out

    if mode == "twinkle":
        # Soft fade in/out on a sparse set of pixels (gentler than sparkle).
        br, bg, bb = solid
        out: list[tuple[int, int, int]] = []
        for i in range(n):
            seed = math.sin(i * 127.1 + port_idx * 19.7) * 43758.5453
            dens = seed - math.floor(seed)
            dim = 0.05
            if dens > 0.58:
                out.append((int(br * dim), int(bg * dim), int(bb * dim)))
                continue
            rate = 0.55 + dens * 1.8
            phase = tt * rate * 2.0 + dens * 36.0 + i * 0.11
            # raised lobe: soft peak, dark between
            v = max(0.0, math.sin(phase)) ** 2.4
            k = dim + (1.0 - dim) * v
            out.append((int(br * k), int(bg * k), int(bb * k)))
        return out

    if mode == "chase":
        # Single bright bead + soft tail wrapping the helix.
        br, bg, bb = solid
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

    if mode == "candypulse":
        # Candy-cane bands that breathe in width and brightness.
        pulse = 0.5 + 0.5 * math.sin(tt * 1.15)
        band = max(6.0, n / 10.0) * (0.72 + 0.55 * pulse)
        edge = 2.25
        period = band * 2.0
        shift = tt * 5.5  # slower than candycane so the pulse reads
        bright = 0.70 + 0.30 * math.sin(tt * 1.15 + 0.6)
        red = (int(220 * bright), int(28 * bright), int(34 * bright))
        white = (int(245 * bright), int(245 * bright), int(240 * bright))
        out = []
        for i in range(n):
            x = (i - shift) % period
            if x < band:
                if band - x < edge:
                    out.append(_lerp_rgb(red, white, _smoothstep(1.0 - (band - x) / edge)))
                elif x < edge:
                    out.append(_lerp_rgb(red, white, _smoothstep(1.0 - x / edge)))
                else:
                    out.append(red)
            else:
                y = x - band
                if band - y < edge:
                    out.append(_lerp_rgb(white, red, _smoothstep(1.0 - (band - y) / edge)))
                elif y < edge:
                    out.append(_lerp_rgb(white, red, _smoothstep(1.0 - y / edge)))
                else:
                    out.append(white)
        return out

    if mode == "theater":
        # Classic rope-light: every 3rd lit, stepping along the strip.
        br, bg, bb = solid
        step = int(tt * 6.0) % 3
        out = []
        for i in range(n):
            if i % 3 == step:
                out.append((br, bg, bb))
            else:
                out.append((max(0, br // 18), max(0, bg // 18), max(0, bb // 18)))
        return out

    if mode == "breathe":
        # Whole-strip brightness sine — calm porch mode.
        br, bg, bb = solid
        # gentle 0.15..1.0 envelope
        env = 0.15 + 0.85 * (0.5 + 0.5 * math.sin(tt * 1.35 + port_idx * 0.4))
        return [(int(br * env), int(bg * env), int(bb * env))] * n

    if mode == "meteor":
        # Short bright tails “falling” down the cane.
        br, bg, bb = solid
        if random.random() < 0.045 * s:
            _fx["meteors"].append(
                {
                    "pos": float(random.uniform(-8, n * 0.2)),
                    "speed": random.uniform(1.6, 3.2),
                    "port": port_idx,
                    "hue": random.random() * 0.08,  # near-white cool tips
                }
            )
        buf = [(max(0, br // 28), max(0, bg // 28), max(0, bb // 28))] * n
        alive = []
        for m in _fx["meteors"]:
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
                # blend port tint into cool tip
                buf[idx] = (
                    min(255, pr + int(br * fall * 0.55 + tip[0] * 0.7)),
                    min(255, pg + int(bg * fall * 0.55 + tip[1] * 0.7)),
                    min(255, pb + int(bb * fall * 0.45 + tip[2] * 0.85)),
                )
            alive.append(m)
        _fx["meteors"] = [m for m in alive if m["pos"] - 14 <= n][-40:]
        return buf

    if mode == "fire":
        # Noisier cousin of embers — hotter flicker, upward heat scroll.
        br, bg, bb = solid
        out = []
        for i in range(n):
            # heat rises: higher index = cooler base, lower = hotter (flame bottom)
            height = i / max(1, n - 1)
            noise = (
                math.sin(tt * 11.0 + i * 0.55 + port_idx)
                + math.sin(tt * 17.0 - i * 0.31)
                + math.sin((i * 0.2 - tt * 4.5) * 3.0)
            ) / 3.0
            heat = max(0.0, min(1.0, 0.45 + 0.55 * noise))
            heat *= 1.0 - height * 0.55  # cooler toward tip
            # orange-white core over port tint
            r = br * (0.25 + 0.4 * heat) + 255 * heat * 0.85
            g = bg * (0.2 + 0.25 * heat) + 140 * heat * heat
            b = bb * (0.15 + 0.1 * heat) + 20 * heat
            out.append((r, g, b))
        return out

    if mode == "wipe":
        # Solid fill sweeping forward then reverse.
        br, bg, bb = solid
        # triangle 0..1..0 over a cycle
        cycle = (tt * 0.35) % 2.0
        if cycle < 1.0:
            edge = cycle * n
        else:
            edge = (2.0 - cycle) * n
        out = []
        for i in range(n):
            if i <= edge:
                # soft leading edge
                d = edge - i
                k = 1.0 if d > 2 else _smoothstep(d / 2.0)
                out.append((int(br * k), int(bg * k), int(bb * k)))
            else:
                out.append((0, 0, 0))
        return out

    if mode == "icicle":
        # White tips bloom then drip down the strip.
        br, bg, bb = solid
        out = [(max(0, br // 20), max(0, bg // 20), max(0, bb // 20))] * n
        # a few staggered drips
        for d in range(5):
            phase = tt * (0.55 + d * 0.08) + d * 1.7 + port_idx * 0.9
            # 0..1 progress of one drip cycle
            u = phase % 1.0
            # bloom near top (low index), then travel down
            if u < 0.18:
                tip = int((u / 0.18) * 8)
                for k in range(tip):
                    v = 1.0 - k / max(1, tip)
                    idx = k
                    out[idx] = (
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

    if mode == "alternate":
        # P1 / P2 ping-pong — helps tell the two canes apart.
        br, bg, bb = solid
        on = (int(tt * 1.1) % 2) == port_idx
        if on:
            env = 0.85 + 0.15 * math.sin(tt * 6.0)
            return [(int(br * env), int(bg * env), int(bb * env))] * n
        return [(max(0, br // 25), max(0, bg // 25), max(0, bb // 25))] * n

    if mode == "snow":
        # Sparse white flakes drifting slowly down the strip.
        br, bg, bb = solid
        if random.random() < 0.08 * s:
            _fx["flakes"].append(
                {
                    "pos": random.uniform(-2, 6),
                    "speed": random.uniform(0.25, 0.7),
                    "port": port_idx,
                    "bright": random.uniform(0.55, 1.0),
                }
            )
        base = (max(0, br // 16), max(0, bg // 16), max(0, bb // 16))
        buf = [base] * n
        alive = []
        for fl in _fx["flakes"]:
            if fl["port"] != port_idx:
                alive.append(fl)
                continue
            fl["pos"] += fl["speed"] * s * 0.7
            if fl["pos"] > n + 2:
                continue
            idx = int(fl["pos"])
            if 0 <= idx < n:
                v = fl["bright"]
                # soft 3px flake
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
        _fx["flakes"] = [fl for fl in alive if fl["pos"] <= n + 2][-60:]
        return buf

    if mode == "mirror":
        # standing wave, mirrored ends — uses solid hue
        h, s_, _ = colorsys.rgb_to_hsv(solid[0] / 255, solid[1] / 255, solid[2] / 255)
        out = []
        for i in range(n):
            x = abs((i / max(1, n - 1)) * 2 - 1)  # 1..0..1
            wave = 0.5 + 0.5 * math.sin(tt * 2.4 + x * 8.0)
            v = (1.0 - x * 0.55) * wave
            out.append(hsv(h + 0.02 * math.sin(tt + i * 0.05), max(0.55, s_), v))
        return out

    return [solid] * n


def _refresh_schedule() -> tuple[bool, bool]:
    """Update schedule_* fields. Returns (want_output, schedule_gate_open)."""
    with _state_lock:
        streaming = _state["streaming"]
        schedule_enabled = _state["schedule_enabled"]
        force_on = _state["force_on"]
        lat = _schedule["latitude"]
        lon = _schedule["longitude"]
        tz_name = _schedule["timezone"]
        on_off = _schedule["on_offset_minutes"]
        off_off = _schedule["off_offset_minutes"]

    if force_on or not schedule_enabled:
        active = True
        on_s = off_s = "manual"
    else:
        now = datetime.now(ZoneInfo(tz_name))
        active, window_on, window_off, _rise, _set = lighting_window(
            now, lat, lon, tz_name, on_off, off_off
        )
        on_s = window_on.strftime("%Y-%m-%d %H:%M")
        off_s = window_off.strftime("%Y-%m-%d %H:%M")

    with _state_lock:
        _state["schedule_active"] = active
        _state["schedule_on"] = on_s
        _state["schedule_off"] = off_s

    want = bool(streaming and active)
    return want, active


def artnet_loop() -> None:
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    interval = 1.0 / REFRESH_HZ
    next_frame = time.perf_counter()
    last_sched = 0.0
    was_on: bool | None = None
    try:
        while True:
            now_mono = time.perf_counter()
            if now_mono - last_sched > 1.0 or was_on is None:
                want_output, _ = _refresh_schedule()
                last_sched = now_mono
            else:
                with _state_lock:
                    want_output = bool(_state["streaming"] and _state["schedule_active"])

            with _state_lock:
                ip = _state["target_ip"]
                default_pixels = _state["pixels"]
                order = _state["color_order"]
                mode = _state["mode"]
                speed = _state["speed"]
                ports = {k: dict(v) for k, v in _state["ports"].items()}

            if was_on is None or want_output != was_on:
                was_on = want_output

            try:
                t = time.perf_counter() - _fx["t0"]
                active_unis: set[int] = set()
                for idx, key in enumerate(("1", "2")):
                    p = ports[key]
                    pixels = port_pixel_count(p, default_pixels)
                    uni = int(p["universe"])
                    active_unis.add(uni)
                    if not want_output or not p.get("enabled", True):
                        frame = [(0, 0, 0)] * pixels
                    else:
                        solid = (int(p["r"]), int(p["g"]), int(p["b"]))
                        frame = render_effect(mode, pixels, t, speed, idx, solid)
                    packet = build_artdmx(uni, rgb_bytes(frame, order))
                    sock.sendto(packet, (ip, ARTNET_PORT))
                # Clear orphan universes so LeDMX does not keep a prior probe/sweep frame.
                if _fx["hard_blackout_frames"] > 0:
                    blank = rgb_bytes([(0, 0, 0)] * 150, order)
                    for uni in range(4):
                        if uni in active_unis:
                            continue
                        sock.sendto(build_artdmx(uni, blank), (ip, ARTNET_PORT))
                    _fx["hard_blackout_frames"] -= 1
                with _state_lock:
                    _state["last_send_ok"] = True
                    _state["last_error"] = ""
                    _state["effect_name"] = mode if want_output else "off"
            except OSError as exc:
                with _state_lock:
                    _state["last_send_ok"] = False
                    _state["last_error"] = str(exc)

            next_frame += interval
            delay = next_frame - time.perf_counter()
            if delay > 0:
                time.sleep(delay)
            else:
                next_frame = time.perf_counter()
    finally:
        sock.close()


def load_config(path: Path) -> None:
    if not path.is_file():
        return
    cfg = json.loads(path.read_text())
    with _state_lock:
        if "target_ip" in cfg:
            _state["target_ip"] = str(cfg["target_ip"])
        if "pixels" in cfg:
            _state["pixels"] = int(cfg["pixels"])
        if "color_order" in cfg:
            _state["color_order"] = str(cfg["color_order"]).upper()
        if "mode" in cfg and str(cfg["mode"]).lower() in MODES:
            _state["mode"] = str(cfg["mode"]).lower()
        if "speed" in cfg:
            _state["speed"] = float(cfg["speed"])
        ports = cfg.get("ports") or {}
        for key in ("1", "2"):
            if key not in ports or not isinstance(ports[key], dict):
                continue
            pc = ports[key]
            if "universe" in pc:
                _state["ports"][key]["universe"] = int(pc["universe"])
            if "pixels" in pc:
                _state["ports"][key]["pixels"] = max(1, min(170, int(pc["pixels"])))
    loc = cfg.get("location") or {}
    sched = cfg.get("schedule") or {}
    if "latitude" in loc:
        _schedule["latitude"] = float(loc["latitude"])
    if "longitude" in loc:
        _schedule["longitude"] = float(loc["longitude"])
    if "timezone" in loc:
        _schedule["timezone"] = str(loc["timezone"])
    if "on_offset_minutes" in sched:
        _schedule["on_offset_minutes"] = float(sched["on_offset_minutes"])
    if "off_offset_minutes" in sched:
        _schedule["off_offset_minutes"] = float(sched["off_offset_minutes"])


HTML = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>xmas-led</title>
<link rel="preconnect" href="https://fonts.googleapis.com" />
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin />
<link href="https://fonts.googleapis.com/css2?family=Syne:wght@600;700;800&family=Public+Sans:opsz,wght@9..40,400;9..40,500;9..40,600&display=swap" rel="stylesheet" />
<style>
  :root {
    --ink: #101613;
    --mute: #4a5a50;
    --line: rgba(16, 22, 19, 0.12);
    --panel: rgba(255, 252, 247, 0.55);
    --ice: #b9d7d2;
    --fir: #1f6b4a;
    --fir-hot: #27855c;
    --berry: #b1332c;
    --paper: #f7f3ec;
  }

  * { box-sizing: border-box; }
  html, body { height: 100%; margin: 0; }
  body {
    font-family: "Public Sans", system-ui, sans-serif;
    color: var(--ink);
    background-color: #d9e2dc;
    background-image:
      radial-gradient(ellipse 900px 520px at 8% -10%, rgba(185, 215, 210, 0.9), transparent 60%),
      radial-gradient(ellipse 700px 480px at 92% 8%, rgba(177, 51, 44, 0.18), transparent 55%),
      radial-gradient(ellipse 600px 400px at 70% 100%, rgba(31, 107, 74, 0.2), transparent 50%),
      linear-gradient(160deg, #e7eee9 0%, #d5dfd8 48%, #cfd6cf 100%);
    background-attachment: fixed;
    overflow-x: hidden;
  }

  /* soft moving light */
  body::before {
    content: "";
    position: fixed;
    inset: -20%;
    background:
      radial-gradient(circle at 30% 40%, rgba(255,255,255,0.35), transparent 28%),
      radial-gradient(circle at 70% 60%, rgba(185, 215, 210, 0.25), transparent 30%);
    animation: drift 18s ease-in-out infinite alternate;
    pointer-events: none;
    z-index: 0;
  }

  .wrap {
    position: relative;
    z-index: 1;
    max-width: 980px;
    margin: 0 auto;
    padding: clamp(1.5rem, 4vw, 3rem) 1.25rem 3.5rem;
  }

  .hero {
    display: grid;
    gap: 1rem;
    margin-bottom: 1.75rem;
    animation: enter 0.8s cubic-bezier(.2,.8,.2,1) both;
  }

  .brand {
    font-family: "Syne", sans-serif;
    font-weight: 800;
    font-size: clamp(3.4rem, 12vw, 6.5rem);
    line-height: 0.86;
    letter-spacing: -0.045em;
    margin: 0;
  }
  .brand span {
    display: inline-block;
    background: linear-gradient(120deg, var(--ink) 20%, var(--fir) 55%, var(--berry) 110%);
    -webkit-background-clip: text;
    background-clip: text;
    color: transparent;
  }

  .lede {
    margin: 0;
    max-width: 28rem;
    font-size: 1.05rem;
    line-height: 1.45;
    color: var(--mute);
  }

  .status {
    display: flex;
    flex-wrap: wrap;
    gap: 0.5rem 1.1rem;
    align-items: center;
    font-size: 0.82rem;
    color: var(--mute);
    animation: enter 0.8s cubic-bezier(.2,.8,.2,1) 0.08s both;
  }
  .pill {
    display: inline-flex;
    align-items: center;
    gap: 0.45rem;
    padding: 0.35rem 0.7rem;
    border: 1px solid var(--line);
    background: var(--panel);
    backdrop-filter: blur(12px);
    border-radius: 0.4rem;
  }
  .live {
    width: 0.45rem; height: 0.45rem; border-radius: 50%;
    background: var(--fir);
    animation: pulse 2.2s ease-in-out infinite;
  }
  .live.bad { background: var(--berry); animation: none; }

  .modes {
    margin: 1.5rem 0 1.25rem;
    animation: enter 0.8s cubic-bezier(.2,.8,.2,1) 0.12s both;
  }
  .modes-label {
    font-size: 0.72rem;
    font-weight: 600;
    letter-spacing: 0.14em;
    text-transform: uppercase;
    color: var(--mute);
    margin: 0 0 0.65rem;
  }
  .mode-rail {
    display: flex;
    flex-wrap: wrap;
    gap: 0.4rem;
  }
  .mode-rail button {
    font: inherit;
    font-weight: 600;
    font-size: 0.92rem;
    border: 1px solid var(--line);
    background: transparent;
    color: var(--ink);
    padding: 0.55rem 0.9rem;
    border-radius: 0.35rem;
    cursor: pointer;
    transition: background 0.2s ease, color 0.2s ease, border-color 0.2s ease, transform 0.15s ease;
  }
  .mode-rail button:hover {
    border-color: rgba(31, 107, 74, 0.45);
    transform: translateY(-1px);
  }
  .mode-rail button.active {
    background: var(--ink);
    border-color: var(--ink);
    color: var(--paper);
  }

  .stage {
    display: grid;
    grid-template-columns: 1fr;
    gap: 1rem;
    animation: enter 0.8s cubic-bezier(.2,.8,.2,1) 0.18s both;
  }
  @media (min-width: 760px) {
    .stage { grid-template-columns: 1fr 1fr; gap: 1.15rem; }
  }

  .port {
    position: relative;
    border: 1px solid var(--line);
    background: var(--panel);
    backdrop-filter: blur(14px);
    border-radius: 1.1rem;
    padding: 1.1rem 1.15rem 1.25rem;
    overflow: hidden;
    transition: transform 0.25s ease;
  }
  .port:focus-within { transform: translateY(-3px); }
  .port-head {
    display: flex;
    justify-content: space-between;
    align-items: baseline;
    margin-bottom: 0.85rem;
  }
  .port-head h2 {
    font-family: "Syne", sans-serif;
    font-weight: 700;
    font-size: 1.55rem;
    letter-spacing: -0.03em;
    margin: 0;
  }
  .port-head .uni {
    font-size: 0.78rem;
    color: var(--mute);
    font-weight: 500;
  }

  .beam {
    position: relative;
    height: clamp(140px, 22vw, 190px);
    border-radius: 0.85rem;
    border: 1px solid var(--line);
    background: #0c100e;
    overflow: hidden;
    margin-bottom: 1rem;
  }
  .beam::after {
    content: "";
    position: absolute;
    inset: 0;
    background:
      linear-gradient(180deg, rgba(255,255,255,0.08), transparent 35%),
      repeating-linear-gradient(
        90deg,
        transparent 0,
        transparent 6px,
        rgba(255,255,255,0.03) 6px,
        rgba(255,255,255,0.03) 7px
      );
    pointer-events: none;
  }
  .beam-core {
    position: absolute;
    inset: 18% 8%;
    border-radius: 999px;
    filter: blur(18px);
    opacity: 0.95;
    transition: background 0.25s ease, opacity 0.25s ease;
    animation: breathe 3.6s ease-in-out infinite;
  }

  .fields {
    display: grid;
    gap: 0.55rem;
  }
  .field {
    display: grid;
    grid-template-columns: 4.8rem 1fr;
    gap: 0.65rem;
    align-items: center;
  }
  label {
    font-size: 0.72rem;
    font-weight: 600;
    letter-spacing: 0.08em;
    text-transform: uppercase;
    color: var(--mute);
  }
  input[type="color"] {
    -webkit-appearance: none; appearance: none;
    width: 100%; height: 2.55rem; border: 0; padding: 0;
    background: transparent; cursor: pointer;
  }
  input[type="color"]::-webkit-color-swatch-wrapper { padding: 0; }
  input[type="color"]::-webkit-color-swatch {
    border: 1px solid var(--line);
    border-radius: 0.45rem;
  }
  input[type="number"], input[type="text"], input[type="range"], select {
    width: 100%;
    height: 2.55rem;
    border: 1px solid var(--line);
    border-radius: 0.45rem;
    padding: 0 0.75rem;
    background: rgba(255,255,255,0.62);
    font: inherit;
    color: var(--ink);
  }
  input[type="range"] {
    padding: 0;
    height: 1.6rem;
    background: transparent;
    border: 0;
  }

  .bar {
    margin-top: 1.35rem;
    display: flex;
    flex-wrap: wrap;
    gap: 0.5rem;
    animation: enter 0.8s cubic-bezier(.2,.8,.2,1) 0.24s both;
  }
  .bar button {
    font: inherit;
    font-weight: 600;
    border: 1px solid var(--line);
    background: rgba(255,255,255,0.55);
    color: var(--ink);
    border-radius: 0.4rem;
    padding: 0.7rem 1.05rem;
    cursor: pointer;
    transition: background 0.2s ease, transform 0.15s ease, border-color 0.2s ease;
  }
  .bar button:hover { background: #fff; transform: translateY(-1px); }
  .bar button.accent {
    background: var(--fir);
    border-color: transparent;
    color: #fff;
  }
  .bar button.accent:hover { background: var(--fir-hot); }
  .bar button.quiet:hover { border-color: var(--berry); color: var(--berry); }

  .setup {
    margin-top: 1.75rem;
    padding-top: 1.25rem;
    border-top: 1px solid var(--line);
    display: grid;
    gap: 0.85rem;
    animation: enter 0.8s cubic-bezier(.2,.8,.2,1) 0.3s both;
  }
  .setup-grid {
    display: grid;
    grid-template-columns: 1fr;
    gap: 0.75rem;
  }
  @media (min-width: 700px) {
    .setup-grid { grid-template-columns: 1.1fr 0.9fr 1.2fr 1fr; }
  }
  .setup .field { grid-template-columns: 1fr; gap: 0.35rem; }
  .note {
    margin: 0;
    font-size: 0.88rem;
    color: var(--mute);
    max-width: 36rem;
  }

  @keyframes enter {
    from { opacity: 0; transform: translateY(14px); }
    to { opacity: 1; transform: translateY(0); }
  }
  @keyframes drift {
    from { transform: translate3d(-2%, -1%, 0) scale(1); }
    to { transform: translate3d(3%, 2%, 0) scale(1.05); }
  }
  @keyframes pulse {
    0%, 100% { opacity: 1; transform: scale(1); }
    50% { opacity: 0.45; transform: scale(0.85); }
  }
  @keyframes breathe {
    0%, 100% { transform: scaleX(1); opacity: 0.85; }
    50% { transform: scaleX(1.04); opacity: 1; }
  }
</style>
</head>
<body>
  <div class="wrap">
    <header class="hero">
      <h1 class="brand"><span>xmas-led</span></h1>
      <p class="lede">Two strips. Web control and solar dusk→dawn in one place.</p>
    </header>

    <div class="status">
      <span class="pill"><span id="live" class="live"></span><span id="statusText">connecting…</span></span>
      <span class="pill" id="targetMeta">—</span>
      <span class="pill" id="modeMeta">mode · candycane</span>
      <span class="pill" id="schedMeta">schedule · …</span>
    </div>

    <section class="modes" aria-label="Effect mode">
      <p class="modes-label">Mode</p>
      <div class="mode-rail" id="modeRail">
        <button type="button" data-mode="solid">Solid</button>
        <button type="button" data-mode="candycane">Candy cane</button>
        <button type="button" data-mode="candypulse">Candy pulse</button>
        <button type="button" data-mode="rainbow">Rainbow</button>
        <button type="button" data-mode="plasma">Plasma</button>
        <button type="button" data-mode="comets">Comets</button>
        <button type="button" data-mode="embers">Embers</button>
        <button type="button" data-mode="fire">Fire</button>
        <button type="button" data-mode="sparkle">Sparkle</button>
        <button type="button" data-mode="twinkle">Twinkle</button>
        <button type="button" data-mode="snow">Snow</button>
        <button type="button" data-mode="chase">Chase</button>
        <button type="button" data-mode="theater">Theater</button>
        <button type="button" data-mode="meteor">Meteor</button>
        <button type="button" data-mode="wipe">Wipe</button>
        <button type="button" data-mode="icicle">Icicle</button>
        <button type="button" data-mode="breathe">Breathe</button>
        <button type="button" data-mode="alternate">Alternate</button>
        <button type="button" data-mode="mirror">Mirror</button>
      </div>
    </section>

    <section class="stage">
      <div class="port">
        <div class="port-head">
          <h2>Port 1</h2>
          <span class="uni">universe <span id="uniLabel1">0</span></span>
        </div>
        <div class="beam"><div class="beam-core" id="beam1"></div></div>
        <div class="fields">
          <div class="field">
            <label for="color1">Tint</label>
            <input type="color" id="color1" value="#b4281c" />
          </div>
          <div class="field">
            <label for="uni1">Universe</label>
            <input type="number" id="uni1" min="0" max="32767" value="0" />
          </div>
          <div class="field">
            <label for="px1">Pixels</label>
            <input type="number" id="px1" min="1" max="170" value="150" />
          </div>
        </div>
      </div>

      <div class="port">
        <div class="port-head">
          <h2>Port 2</h2>
          <span class="uni">universe <span id="uniLabel2">1</span></span>
        </div>
        <div class="beam"><div class="beam-core" id="beam2"></div></div>
        <div class="fields">
          <div class="field">
            <label for="color2">Tint</label>
            <input type="color" id="color2" value="#145a37" />
          </div>
          <div class="field">
            <label for="uni2">Universe</label>
            <input type="number" id="uni2" min="0" max="32767" value="1" />
          </div>
          <div class="field">
            <label for="px2">Pixels</label>
            <input type="number" id="px2" min="1" max="170" value="150" />
          </div>
        </div>
      </div>
    </section>

    <div class="bar">
      <button type="button" class="accent" id="btnWhite">Both white</button>
      <button type="button" id="btnIdentify">Identify</button>
      <button type="button" class="quiet" id="btnOff">Blackout</button>
      <button type="button" id="btnSchedule">Solar schedule on</button>
      <button type="button" class="quiet" id="btnForce">Force on</button>
    </div>

    <section class="setup">
      <p class="note">Solar schedule blacks the strips out after dawn (and before dusk) unless you force on. Candy cane is red/white bands for a PVC helix. Color order is GRB.</p>
      <div class="setup-grid">
        <div class="field">
          <label for="order">Color order</label>
          <select id="order">
            <option value="RGB">RGB</option>
            <option value="GRB" selected>GRB</option>
            <option value="BRG">BRG</option>
            <option value="GBR">GBR</option>
            <option value="BGR">BGR</option>
            <option value="RBG">RBG</option>
          </select>
        </div>
        <div class="field">
          <label for="speed">Speed <span id="speedVal">0.8</span></label>
          <input type="range" id="speed" min="0.2" max="2.5" step="0.1" value="0.8" />
        </div>
        <div class="field">
          <label for="ip">Controller IP</label>
          <input type="text" id="ip" value="192.168.1.50" />
        </div>
      </div>
    </section>
  </div>

<script>
const $ = (id) => document.getElementById(id);
let currentMode = "candycane";
let scheduleEnabled = true;
let forceOn = false;

function hexToRgb(hex) {
  const n = parseInt(hex.slice(1), 16);
  return { r: (n >> 16) & 255, g: (n >> 8) & 255, b: n & 255 };
}
function rgbToHex(r, g, b) {
  return "#" + [r, g, b].map((v) => v.toString(16).padStart(2, "0")).join("");
}
function paintBeam(id, hex) {
  $(id).style.background =
    `radial-gradient(circle at 50% 50%, ${hex} 0%, ${hex}88 35%, transparent 70%)`;
}
function setModeUI(mode) {
  currentMode = mode;
  document.querySelectorAll("#modeRail button").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.mode === mode);
  });
  $("modeMeta").textContent = `mode · ${mode}`;
}
function setScheduleButtons() {
  $("btnSchedule").textContent = scheduleEnabled ? "Solar schedule on" : "Solar schedule off";
  $("btnForce").textContent = forceOn ? "Force on · active" : "Force on";
}

async function pushState(extra = {}) {
  const body = {
    target_ip: $("ip").value.trim(),
    color_order: $("order").value,
    mode: currentMode,
    speed: Number($("speed").value),
    streaming: true,
    schedule_enabled: scheduleEnabled,
    force_on: forceOn,
    ports: {
      "1": {
        ...hexToRgb($("color1").value),
        universe: Number($("uni1").value),
        pixels: Number($("px1").value),
        enabled: true,
      },
      "2": {
        ...hexToRgb($("color2").value),
        universe: Number($("uni2").value),
        pixels: Number($("px2").value),
        enabled: true,
      },
    },
    ...extra,
  };
  const res = await fetch("/api/state", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  return res.json();
}

async function pullState() {
  const res = await fetch("/api/state");
  const s = await res.json();
  $("ip").value = s.target_ip;
  $("order").value = s.color_order;
  $("speed").value = s.speed ?? 1;
  $("speedVal").textContent = Number(s.speed ?? 1).toFixed(1);
  setModeUI(s.mode || "candycane");
  scheduleEnabled = !!s.schedule_enabled;
  forceOn = !!s.force_on;
  setScheduleButtons();
  const pxParts = [];
  for (const [id, p] of Object.entries(s.ports)) {
    const hex = rgbToHex(p.r, p.g, p.b);
    $(`color${id}`).value = hex;
    $(`uni${id}`).value = p.universe;
    $(`uniLabel${id}`).textContent = p.universe;
    const px = p.pixels ?? s.pixels ?? 150;
    $(`px${id}`).value = px;
    pxParts.push(`P${id} ${px}px`);
    paintBeam(`beam${id}`, hex);
  }
  $("targetMeta").textContent = `${s.target_ip}:6454 · ${pxParts.join(" · ")} · ${s.color_order}`;
  const gated = s.schedule_enabled && !s.force_on && !s.schedule_active;
  if (!s.streaming) {
    $("statusText").textContent = "paused";
  } else if (gated) {
    $("statusText").textContent = "solar off (daytime)";
  } else if (s.last_send_ok) {
    $("statusText").textContent = s.force_on ? "Art-Net live · forced" : "Art-Net live";
  } else {
    $("statusText").textContent = `send error: ${s.last_error || "?"}`;
  }
  $("live").classList.toggle("bad", !s.last_send_ok || !s.streaming || gated);
  if (s.force_on) {
    $("schedMeta").textContent = "schedule · forced on";
  } else if (!s.schedule_enabled) {
    $("schedMeta").textContent = "schedule · disabled";
  } else {
    $("schedMeta").textContent = s.schedule_active
      ? `on until ${s.schedule_off || "?"}`
      : `off until ${s.schedule_on || "?"}`;
  }
  return s;
}

function bind() {
  document.querySelectorAll("#modeRail button").forEach((btn) => {
    btn.addEventListener("click", async () => {
      setModeUI(btn.dataset.mode);
      await pushState({ mode: btn.dataset.mode });
    });
  });

  ["color1", "color2", "uni1", "uni2", "px1", "px2", "order", "ip", "speed"].forEach((id) => {
    $(id).addEventListener("input", async () => {
      if (id === "speed") $("speedVal").textContent = Number($("speed").value).toFixed(1);
      paintBeam("beam1", $("color1").value);
      paintBeam("beam2", $("color2").value);
      $("uniLabel1").textContent = $("uni1").value;
      $("uniLabel2").textContent = $("uni2").value;
      await pushState();
    });
  });

  $("btnOff").onclick = async () => {
    setModeUI("solid");
    $("color1").value = "#000000";
    $("color2").value = "#000000";
    paintBeam("beam1", "#000000");
    paintBeam("beam2", "#000000");
    // hard_blackout also clears orphan Art-Net universes the LeDMX may still be holding
    await pushState({ mode: "solid", hard_blackout: true });
  };
  $("btnWhite").onclick = async () => {
    setModeUI("solid");
    $("color1").value = "#ffffff";
    $("color2").value = "#ffffff";
    paintBeam("beam1", "#ffffff");
    paintBeam("beam2", "#ffffff");
    await pushState({ mode: "solid" });
  };
  $("btnIdentify").onclick = async () => {
    setModeUI("solid");
    $("color1").value = "#ff0000";
    $("color2").value = "#00ff00";
    paintBeam("beam1", "#ff0000");
    paintBeam("beam2", "#00ff00");
    await pushState({ mode: "solid" });
  };
  $("btnSchedule").onclick = async () => {
    scheduleEnabled = !scheduleEnabled;
    if (scheduleEnabled) forceOn = false;
    setScheduleButtons();
    await pushState({ schedule_enabled: scheduleEnabled, force_on: forceOn });
    await pullState();
  };
  $("btnForce").onclick = async () => {
    forceOn = !forceOn;
    if (forceOn) scheduleEnabled = true;
    setScheduleButtons();
    await pushState({ force_on: forceOn, schedule_enabled: scheduleEnabled, streaming: true });
    await pullState();
  };
}

bind();
pullState();
setInterval(pullState, 2500);
</script>
</body>
</html>
"""


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt: str, *args) -> None:
        print(f"[http] {self.address_string()} {fmt % args}")

    def _json(self, code: int, obj: dict) -> None:
        raw = json.dumps(obj).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def _html(self, page: str) -> None:
        data = page.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:
        path = urlparse(self.path).path
        if path in ("/", "/index.html"):
            self._html(HTML)
            return
        if path == "/api/state":
            with _state_lock:
                self._json(200, dict(_state))
            return
        self._json(404, {"error": "not found"})

    def do_POST(self) -> None:
        path = urlparse(self.path).path
        if path != "/api/state":
            self._json(404, {"error": "not found"})
            return
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length) if length else b"{}"
        try:
            body = json.loads(raw.decode("utf-8") or "{}")
        except json.JSONDecodeError:
            self._json(400, {"error": "bad json"})
            return

        with _state_lock:
            if "target_ip" in body:
                _state["target_ip"] = str(body["target_ip"])
            if "pixels" in body:
                _state["pixels"] = max(1, min(170, int(body["pixels"])))
            if "color_order" in body:
                _state["color_order"] = str(body["color_order"]).upper()
            if "mode" in body:
                mode = str(body["mode"]).lower()
                if mode in MODES:
                    _state["mode"] = mode
            if "speed" in body:
                _state["speed"] = max(0.1, min(3.0, float(body["speed"])))
            if "streaming" in body:
                _state["streaming"] = bool(body["streaming"])
            if "schedule_enabled" in body:
                _state["schedule_enabled"] = bool(body["schedule_enabled"])
            if "force_on" in body:
                _state["force_on"] = bool(body["force_on"])
            if body.get("hard_blackout"):
                # ~1s of black on unused universes 0–3 (LeDMX holds last frame otherwise)
                _fx["hard_blackout_frames"] = max(_fx["hard_blackout_frames"], REFRESH_HZ)
            if "ports" in body and isinstance(body["ports"], dict):
                for key, val in body["ports"].items():
                    if key not in _state["ports"] or not isinstance(val, dict):
                        continue
                    port = _state["ports"][key]
                    for field in ("universe", "r", "g", "b", "pixels"):
                        if field in val:
                            port[field] = int(val[field])
                    if "enabled" in val:
                        port["enabled"] = bool(val["enabled"])
                    port["r"] = max(0, min(255, port["r"]))
                    port["g"] = max(0, min(255, port["g"]))
                    port["b"] = max(0, min(255, port["b"]))
                    if "pixels" in port:
                        port["pixels"] = max(1, min(170, int(port["pixels"])))
            snapshot = dict(_state)
        self._json(200, snapshot)


def main() -> None:
    parser = argparse.ArgumentParser(description="xmas-led web UI + solar schedule")
    parser.add_argument(
        "--config",
        type=Path,
        default=Path(__file__).resolve().parent / "config.json",
    )
    parser.add_argument("--host", default=HTTP_HOST)
    parser.add_argument("--port", type=int, default=HTTP_PORT)
    args = parser.parse_args()
    load_config(args.config)
    _refresh_schedule()

    worker = threading.Thread(target=artnet_loop, name="artnet", daemon=True)
    worker.start()
    server = ThreadingHTTPServer((args.host, args.port), Handler)
    with _state_lock:
        tip = _state["target_ip"]
        mode = _state["mode"]
        order = _state["color_order"]
        default_px = _state["pixels"]
        ports_snap = {k: dict(v) for k, v in _state["ports"].items()}
    px_desc = " · ".join(
        f"P{k}={port_pixel_count(p, default_px)}" for k, p in ports_snap.items()
    )
    print(f"xmas-led UI  http://{args.host}:{args.port}")
    print(f"Art-Net   -> {tip}:{ARTNET_PORT}  ({px_desc}, order={order}, mode={mode})")
    print(
        f"Solar     lat={_schedule['latitude']} lon={_schedule['longitude']} "
        f"tz={_schedule['timezone']}  on@sunset{_schedule['on_offset_minutes']:+g}m "
        f"off@sunrise{_schedule['off_offset_minutes']:+g}m"
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down…")
    finally:
        with _state_lock:
            tip = _state["target_ip"]
            order = _state["color_order"]
            default_px = _state["pixels"]
            ports = {k: dict(v) for k, v in _state["ports"].items()}
        time.sleep(0.15)
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            for p in ports.values():
                n = port_pixel_count(p, default_px)
                blank = rgb_bytes([(0, 0, 0)] * n, order)
                sock.sendto(build_artdmx(int(p["universe"]), blank), (tip, ARTNET_PORT))
            sock.close()
        except OSError:
            pass
        server.server_close()


if __name__ == "__main__":
    main()
