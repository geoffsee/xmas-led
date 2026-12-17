#!/usr/bin/env python3
"""Walk a bright marker along Output 1 so we can count strip length."""

from __future__ import annotations

import socket
import struct
import time

TARGET_IP = "192.168.1.50"
ARTNET_PORT = 6454
# LeDMX Port 1 is usually Art-Net universe 0 (displayed as Uni 1 on the unit)
UNIVERSES = (0, 1)  # try both common mappings; same physical port often listens to one
PIXELS_PER_UNIVERSE = 170  # 510 channels / 3
MAX_PIXELS = PIXELS_PER_UNIVERSE * 2  # cover 2 universes if Port 1 is chained
STEP_SECONDS = 0.08  # ~12.5 px/s — slow enough to watch
HOLD_ALL_SECONDS = 3.0


def artnet_header(opcode: int) -> bytes:
    return b"Art-Net\x00" + struct.pack("<H", opcode) + b"\x00\x0e"


def build_artdmx(universe: int, data: bytes) -> bytes:
    length = len(data)
    if length % 2:
        data = data + b"\x00"
        length += 1
    packet = artnet_header(0x5000)
    packet += b"\x00\x00"
    packet += struct.pack("<H", universe)
    packet += struct.pack(">H", length)
    packet += data
    return packet


def blank_universe() -> bytearray:
    return bytearray(PIXELS_PER_UNIVERSE * 3)


def send_frames(sock: socket.socket, frames: dict[int, bytes]) -> None:
    for uni, data in frames.items():
        sock.sendto(build_artdmx(uni, data), (TARGET_IP, ARTNET_PORT))


def main() -> None:
    print(f"Pixel count walk -> {TARGET_IP}:{ARTNET_PORT}")
    print(f"Universes tried: {UNIVERSES}")
    print(f"Walking a white pixel 0..{MAX_PIXELS - 1} ({STEP_SECONDS:.2f}s each)")
    print(
        "Watch the strip: note the last index that lights, then it will fill solid white briefly."
    )
    print()

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        # Clear first
        empty = {u: bytes(blank_universe()) for u in UNIVERSES}
        for _ in range(10):
            send_frames(sock, empty)
            time.sleep(0.05)

        # Chase
        for idx in range(MAX_PIXELS):
            frames = {u: blank_universe() for u in UNIVERSES}
            uni_offset = idx // PIXELS_PER_UNIVERSE
            local = idx % PIXELS_PER_UNIVERSE
            # Light on every candidate universe mapping at the local index
            # so whichever Port 1 listens to will show the chase.
            for base_uni in UNIVERSES:
                uni = base_uni + uni_offset
                if uni not in frames:
                    frames[uni] = blank_universe()
                buf = frames[uni]
                o = local * 3
                buf[o : o + 3] = b"\xff\xff\xff"
            send_frames(sock, {u: bytes(b) for u, b in frames.items()})
            if idx % 10 == 0:
                print(f"  marker at pixel {idx}")
            time.sleep(STEP_SECONDS)

        # Fill solid white across both universes (up to 340)
        print()
        print(
            f"Filling solid white on universes {UNIVERSES[0]}..{UNIVERSES[0] + 1} "
            f"and {UNIVERSES[1]}..{UNIVERSES[1] + 1} for {HOLD_ALL_SECONDS:.0f}s"
        )
        white = bytes([255, 255, 255] * PIXELS_PER_UNIVERSE)
        fill = {}
        for base in UNIVERSES:
            fill[base] = white
            fill[base + 1] = white
        end = time.time() + HOLD_ALL_SECONDS
        while time.time() < end:
            send_frames(sock, fill)
            time.sleep(0.05)

        # Off
        for _ in range(20):
            send_frames(sock, empty)
            time.sleep(0.05)
        print("Done (off). Tell me roughly where the chase stopped / how much of the strip lit.")
    finally:
        sock.close()


if __name__ == "__main__":
    main()
