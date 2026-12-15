#!/usr/bin/env python3
"""Boot-time Art-Net lighting daemon with solar dusk→dawn schedule."""

from __future__ import annotations

import argparse
import json
import logging
import signal
import socket
import struct
import sys
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from sun import lighting_window

log = logging.getLogger("xmas-led")

_running = True


def _on_signal(signum, frame) -> None:  # noqa: ARG001
    global _running
    log.info("signal %s — shutting down", signum)
    _running = False


def load_config(path: Path) -> dict:
    with path.open() as f:
        return json.load(f)


def encode_color(r: int, g: int, b: int, order: str) -> tuple[int, int, int]:
    order = order.upper()
    return {
        "RGB": (r, g, b),
        "GRB": (g, r, b),
        "BRG": (b, r, g),
        "GBR": (g, b, r),
        "BGR": (b, g, r),
        "RBG": (r, b, g),
    }.get(order, (r, g, b))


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
        out[j], out[j + 1], out[j + 2] = c0, c1, c2
    return bytes(out)


def _smoothstep(t: float) -> float:
    t = max(0.0, min(1.0, t))
    return t * t * (3.0 - 2.0 * t)


def _lerp(
    a: tuple[int, int, int], b: tuple[int, int, int], t: float
) -> tuple[int, int, int]:
    t = max(0.0, min(1.0, t))
    return (
        int(a[0] + (b[0] - a[0]) * t),
        int(a[1] + (b[1] - a[1]) * t),
        int(a[2] + (b[2] - a[2]) * t),
    )


def render_candycane(n: int, t: float, speed: float) -> list[tuple[int, int, int]]:
    s = max(0.15, float(speed))
    tt = t * s
    band = max(6.0, n / 10.0)
    edge = 2.25
    period = band * 2.0
    shift = tt * 8.0
    red = (220, 28, 34)
    white = (245, 245, 240)
    out: list[tuple[int, int, int]] = []
    for i in range(n):
        x = (i - shift) % period
        if x < band:
            if band - x < edge:
                out.append(_lerp(red, white, _smoothstep(1.0 - (band - x) / edge)))
            elif x < edge:
                out.append(_lerp(red, white, _smoothstep(1.0 - x / edge)))
            else:
                out.append(red)
        else:
            y = x - band
            if band - y < edge:
                out.append(_lerp(white, red, _smoothstep(1.0 - (band - y) / edge)))
            elif y < edge:
                out.append(_lerp(white, red, _smoothstep(1.0 - y / edge)))
            else:
                out.append(white)
    return out


def solid(n: int, rgb: tuple[int, int, int]) -> list[tuple[int, int, int]]:
    return [rgb] * n


def send_frame(
    sock: socket.socket,
    ip: str,
    port: int,
    universes: list[int],
    frame: list[tuple[int, int, int]],
    order: str,
) -> None:
    payload = rgb_bytes(frame, order)
    for uni in universes:
        sock.sendto(build_artdmx(uni, payload), (ip, port))


def main() -> int:
    parser = argparse.ArgumentParser(description="xmas-led Art-Net daemon")
    parser.add_argument(
        "--config",
        type=Path,
        default=Path(__file__).resolve().parent / "config.json",
    )
    parser.add_argument(
        "--force-on",
        action="store_true",
        help="Ignore solar schedule (always run effect)",
    )
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    cfg = load_config(args.config)
    loc = cfg["location"]
    sched = cfg["schedule"]
    ip = cfg["target_ip"]
    artnet_port = int(cfg.get("artnet_port", 6454))
    pixels = int(cfg["pixels"])
    order = cfg.get("color_order", "GRB")
    speed = float(cfg.get("speed", 0.8))
    hz = float(cfg.get("refresh_hz", 60))
    universes = [int(p["universe"]) for p in cfg["ports"].values()]
    lat = float(loc["latitude"])
    lon = float(loc["longitude"])
    tz_name = loc["timezone"]
    on_off = float(sched.get("on_offset_minutes", -20))
    off_off = float(sched.get("off_offset_minutes", 20))

    signal.signal(signal.SIGINT, _on_signal)
    signal.signal(signal.SIGTERM, _on_signal)

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    interval = 1.0 / hz
    t0 = time.perf_counter()
    next_frame = time.perf_counter()
    last_schedule_log = 0.0
    was_active: bool | None = None

    log.info(
        "xmas-led daemon → %s:%s  %spx  universes=%s  order=%s  mode=%s",
        ip,
        artnet_port,
        pixels,
        universes,
        order,
        cfg.get("mode", "candycane"),
    )
    log.info(
        "solar schedule lat=%.4f lon=%.4f tz=%s  on@sunset%+gmin  off@sunrise%+gmin",
        lat,
        lon,
        tz_name,
        on_off,
        off_off,
    )

    try:
        while _running:
            now = datetime.now(ZoneInfo(tz_name))
            if args.force_on:
                active = True
                window_on = window_off = rise = sunset = now
            else:
                active, window_on, window_off, rise, sunset = lighting_window(
                    now, lat, lon, tz_name, on_off, off_off
                )

            if was_active is None or active != was_active:
                if active:
                    log.info(
                        "LIGHTS ON  (window %s → %s; sunrise=%s sunset=%s)",
                        window_on.strftime("%H:%M"),
                        window_off.strftime("%H:%M"),
                        rise.strftime("%H:%M"),
                        sunset.strftime("%H:%M"),
                    )
                else:
                    log.info(
                        "LIGHTS OFF (next on %s; sunrise=%s sunset=%s)",
                        window_on.strftime("%Y-%m-%d %H:%M")
                        if now < window_on
                        else (sunset.strftime("%H:%M") + " today"),
                        rise.strftime("%H:%M"),
                        sunset.strftime("%H:%M"),
                    )
                    # Explicit blackout so controller doesn't hold last frame
                    send_frame(
                        sock, ip, artnet_port, universes, solid(pixels, (0, 0, 0)), order
                    )
                was_active = active

            # Periodic schedule reminder
            if time.perf_counter() - last_schedule_log > 600:
                log.info(
                    "status active=%s  now=%s  on=%s  off=%s",
                    active,
                    now.strftime("%H:%M"),
                    window_on.strftime("%m-%d %H:%M"),
                    window_off.strftime("%m-%d %H:%M"),
                )
                last_schedule_log = time.perf_counter()

            if active:
                t = time.perf_counter() - t0
                frame = render_candycane(pixels, t, speed)
                try:
                    send_frame(sock, ip, artnet_port, universes, frame, order)
                except OSError as exc:
                    log.warning("Art-Net send failed: %s", exc)
                next_frame += interval
                delay = next_frame - time.perf_counter()
                if delay > 0:
                    time.sleep(delay)
                else:
                    next_frame = time.perf_counter()
            else:
                # Idle day: keep a slow black heartbeat so a reboot mid-day clears pixels
                try:
                    send_frame(
                        sock, ip, artnet_port, universes, solid(pixels, (0, 0, 0)), order
                    )
                except OSError:
                    pass
                next_frame = time.perf_counter() + 1.0
                time.sleep(1.0)
    finally:
        try:
            for _ in range(10):
                send_frame(
                    sock, ip, artnet_port, universes, solid(pixels, (0, 0, 0)), order
                )
                time.sleep(0.05)
        except OSError:
            pass
        sock.close()
        log.info("stopped")
    return 0


if __name__ == "__main__":
    sys.exit(main())
