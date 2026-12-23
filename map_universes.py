#!/usr/bin/env python3
"""Map Art-Net universes to physical ports with distinct colors."""

from __future__ import annotations

import socket
import struct
import time

from pi.pixel_output import without_orange

TARGET_IP = "192.168.1.50"
ARTNET_PORT = 6454
PIXELS = 150
HOLD = 8.0

# universe -> (R, G, B, label)
MAP = {
    0: (255, 0, 0, "RED"),
    1: (0, 255, 0, "GREEN"),
    2: (255, 255, 255, "WHITE"),
}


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


def main() -> None:
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    packets = {uni: build_artdmx(uni, solid(r, g, b)) for uni, (r, g, b, _) in MAP.items()}
    off = {uni: build_artdmx(uni, solid(0, 0, 0)) for uni in MAP}

    print(f"Universe color map -> {TARGET_IP}:{ARTNET_PORT}")
    print(f"Holding {HOLD:.0f}s with ALL of these at once:")
    for uni, (r, g, b, name) in MAP.items():
        print(f"  Art-Net universe {uni} = {name}  RGB=({r},{g},{b})")
    print()
    print("Look at the two strips and tell me:")
    print("  Port 1 color?   Port 2 color?")
    print()

    try:
        end = time.time() + HOLD
        while time.time() < end:
            for packet in packets.values():
                sock.sendto(packet, (TARGET_IP, ARTNET_PORT))
            time.sleep(0.05)

        print("Clearing…")
        for _ in range(20):
            for packet in off.values():
                sock.sendto(packet, (TARGET_IP, ARTNET_PORT))
            time.sleep(0.05)
        print("Off.")
    finally:
        sock.close()


if __name__ == "__main__":
    main()
