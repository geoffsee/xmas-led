#!/usr/bin/env python3
"""Flash Port 2 candidates (Art-Net universes) with 150 white pixels."""

from __future__ import annotations

import socket
import struct
import time

from pi.pixel_output import without_orange

TARGET_IP = "192.168.1.50"
ARTNET_PORT = 6454
PIXELS = 150
HOLD = 4.0
# Port 2 is usually the next universe after Port 1.
# If Port 1 = Art-Net 0, Port 2 ≈ 1; if Port 1 = 1, Port 2 ≈ 2.
CANDIDATES = (1, 2, 3)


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


def solid(r: int, g: int, b: int) -> bytes:
    return bytes(without_orange(r, g, b) * PIXELS)


def stream(sock: socket.socket, universe: int, color: tuple[int, int, int], seconds: float) -> None:
    packet = build_artdmx(universe, solid(*color))
    end = time.time() + seconds
    while time.time() < end:
        sock.sendto(packet, (TARGET_IP, ARTNET_PORT))
        time.sleep(0.05)


def main() -> None:
    print(f"Port 2 probe -> {TARGET_IP}:{ARTNET_PORT}, {PIXELS} pixels")
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        for uni in CANDIDATES:
            print(f"WHITE on Art-Net universe {uni} for {HOLD:.0f}s (watch Port 2 strip only)")
            stream(sock, uni, (255, 255, 255), HOLD)
            stream(sock, uni, (0, 0, 0), 1.0)
            print(f"  off u{uni}")
        print("Done — which universe lit Port 2?")
    finally:
        sock.close()


if __name__ == "__main__":
    main()
