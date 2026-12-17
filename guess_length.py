#!/usr/bin/env python3
"""Light exactly N pixels white on Port 1 candidates; pause between guesses."""

from __future__ import annotations

import socket
import struct
import sys
import time

TARGET_IP = "192.168.1.50"
ARTNET_PORT = 6454
UNIVERSES = (0, 1)
PIXELS_PER_UNIVERSE = 170
HOLD = 4.0


def artnet_header(opcode: int) -> bytes:
    return b"Art-Net\x00" + struct.pack("<H", opcode) + b"\x00\x0e"


def build_artdmx(universe: int, data: bytes) -> bytes:
    length = len(data)
    if length % 2:
        data = data + b"\x00"
        length += 1
    return (
        artnet_header(0x5000)
        + b"\x00\x00"
        + struct.pack("<H", universe)
        + struct.pack(">H", length)
        + data
    )


def frames_for_count(n: int) -> dict[int, bytes]:
    """First n pixels white across universe chain; blank the rest."""
    out: dict[int, bytearray] = {}
    for base in UNIVERSES:
        # clear two universes worth for each base mapping
        for off in (0, 1):
            out[base + off] = bytearray(PIXELS_PER_UNIVERSE * 3)

    for idx in range(n):
        uni_off = idx // PIXELS_PER_UNIVERSE
        local = idx % PIXELS_PER_UNIVERSE
        o = local * 3
        for base in UNIVERSES:
            uni = base + uni_off
            out[uni][o : o + 3] = b"\xff\xff\xff"

    return {u: bytes(b) for u, b in out.items()}


def stream(sock: socket.socket, frames: dict[int, bytes], seconds: float) -> None:
    end = time.time() + seconds
    while time.time() < end:
        for uni, data in frames.items():
            sock.sendto(build_artdmx(uni, data), (TARGET_IP, ARTNET_PORT))
        time.sleep(0.05)


def main() -> None:
    counts = [50, 100, 150, 170, 200, 250, 300, 340]
    if len(sys.argv) > 1:
        counts = [int(x) for x in sys.argv[1:]]

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        for n in counts:
            print(
                f"Lighting first {n} pixels white for {HOLD:.0f}s — "
                f"is the WHOLE strip lit? (dark tail means N is too small)"
            )
            stream(sock, frames_for_count(n), HOLD)
            stream(sock, frames_for_count(0), 1.0)
            print(f"  …off after {n}")
            print()
        print("Done. Smallest N where the whole strip was lit ≈ LED count.")
    finally:
        sock.close()


if __name__ == "__main__":
    main()
