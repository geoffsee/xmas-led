#!/usr/bin/env python3
"""Determine RGB vs GRB on Port 1 (Art-Net universe 0)."""

from __future__ import annotations

import socket
import struct
import time

TARGET_IP = "192.168.1.50"
ARTNET_PORT = 6454
PIXELS = 150
HOLD = 5.0
UNIVERSES = (0, 1, 2)  # clear neighbors too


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


def solid(c0: int, c1: int, c2: int) -> bytes:
    return bytes([c0, c1, c2] * PIXELS)


def stream_all(sock: socket.socket, by_uni: dict[int, bytes], seconds: float) -> None:
    packets = {u: build_artdmx(u, d) for u, d in by_uni.items()}
    end = time.time() + seconds
    while time.time() < end:
        for p in packets.values():
            sock.sendto(p, (TARGET_IP, ARTNET_PORT))
        time.sleep(0.05)


def main() -> None:
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    off = {u: solid(0, 0, 0) for u in UNIVERSES}
    try:
        print("Color-order check on universe 0 only (others held black).")
        print("Watch Port 1 (and note if Port 2 stays dark).\n")

        steps = [
            ((255, 0, 0), "bytes (255,0,0) — if RGB→RED, if GRB→GREEN"),
            ((0, 255, 0), "bytes (0,255,0) — if RGB→GREEN, if GRB→RED"),
            ((0, 0, 255), "bytes (0,0,255) — BLUE either way"),
        ]
        for color, label in steps:
            frames = dict(off)
            frames[0] = solid(*color)
            print(f"Universe 0: {label}  ({HOLD:.0f}s)")
            stream_all(sock, frames, HOLD)
            stream_all(sock, off, 1.0)
            print("  off\n")
        print("Done. Tell me the three colors you saw on Port 1.")
    finally:
        sock.close()


if __name__ == "__main__":
    main()
