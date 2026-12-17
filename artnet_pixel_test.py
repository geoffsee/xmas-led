#!/usr/bin/env python3
"""Minimal Art-Net lighting test for DMXking LeDMX4 PRO."""

from __future__ import annotations

import socket
import struct
import time

from pi.pixel_output import without_orange

TARGET_IP = "192.168.1.50"
ARTNET_PORT = 6454
PIXEL_COUNT = 20  # first ~20 pixels
CHANNELS = PIXEL_COUNT * 3  # RGB
HOLD_SECONDS = 4.0
REFRESH_HZ = 20


def artnet_header(opcode: int) -> bytes:
    # "Art-Net\0" + OpCode (little-endian) + ProtVerHi + ProtVerLo
    return b"Art-Net\x00" + struct.pack("<H", opcode) + b"\x00\x0e"


def build_artpoll() -> bytes:
    # OpPoll = 0x2000; TalkToMe=0x06 (reply unicast + diagnostics), Priority=0
    return artnet_header(0x2000) + b"\x06\x00"


def build_artdmx(universe: int, data: bytes) -> bytes:
    # OpDmx = 0x5000
    # Sequence, Physical, Universe (LE), Length (BE), DMX data
    length = len(data)
    if length % 2:
        data = data + b"\x00"
        length += 1
    packet = artnet_header(0x5000)
    packet += b"\x00"  # Sequence (0 = disabled)
    packet += b"\x00"  # Physical
    packet += struct.pack("<H", universe)  # Universe little-endian
    packet += struct.pack(">H", length)  # Length big-endian
    packet += data
    return packet


def solid_rgb(r: int, g: int, b: int, pixels: int = PIXEL_COUNT) -> bytes:
    return bytes(without_orange(r, g, b) * pixels)


def send_and_listen_poll(sock: socket.socket, timeout: float = 1.5) -> None:
    poll = build_artpoll()
    print(f"[ArtPoll] Sending to {TARGET_IP}:{ARTNET_PORT} ({len(poll)} bytes)")
    sock.sendto(poll, (TARGET_IP, ARTNET_PORT))
    sock.settimeout(timeout)
    deadline = time.time() + timeout
    replies = 0
    while time.time() < deadline:
        try:
            data, addr = sock.recvfrom(2048)
        except TimeoutError:
            break
        replies += 1
        opcode = struct.unpack_from("<H", data, 8)[0] if len(data) >= 10 else None
        print(
            f"[ArtPoll] Reply #{replies} from {addr[0]}:{addr[1]} "
            f"({len(data)} bytes, OpCode=0x{opcode:04X})"
            if opcode is not None
            else f"[ArtPoll] Reply #{replies} from {addr[0]}:{addr[1]} ({len(data)} bytes)"
        )
        if len(data) >= 26 and data[:8] == b"Art-Net\x00":
            # ArtPollReply short ID / long name fields (offsets 26 and 44)
            short = data[26:44].split(b"\x00", 1)[0].decode("ascii", errors="replace")
            long_name = data[44:108].split(b"\x00", 1)[0].decode("ascii", errors="replace")
            print(f"         ShortName={short!r}  LongName={long_name!r}")
    if replies == 0:
        print("[ArtPoll] No reply (device may still accept Art-Net DMX — continuing)")


def stream_universe(
    sock: socket.socket,
    universe: int,
    color: tuple[int, int, int],
    duration: float,
    label: str,
) -> None:
    r, g, b = color
    payload = solid_rgb(r, g, b)
    packet = build_artdmx(universe, payload)
    interval = 1.0 / REFRESH_HZ
    frames = max(1, int(duration * REFRESH_HZ))
    print(
        f"[ArtDmx] {label}: universe={universe} -> {TARGET_IP}:{ARTNET_PORT} "
        f"RGB=({r},{g},{b}) pixels={PIXEL_COUNT} channels={CHANNELS} "
        f"packet={len(packet)}B for {duration:.1f}s @ {REFRESH_HZ}Hz"
    )
    for _ in range(frames):
        sock.sendto(packet, (TARGET_IP, ARTNET_PORT))
        time.sleep(interval)


def main() -> None:
    print(f"Art-Net pixel test -> {TARGET_IP}:{ARTNET_PORT}")
    print(f"Lighting first {PIXEL_COUNT} RGB pixels (channels 1–{CHANNELS})")
    print()

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        # Bind so we can receive ArtPollReply; ephemeral port is fine
        sock.bind(("", 0))
        print(f"Local bind: {sock.getsockname()}")
        print()

        send_and_listen_poll(sock)
        print()

        # Universe 1 (Art-Net net:subnet:universe often shown as 0:0:0 = universe 0,
        # but LeDMX units commonly map Output 1 to Art-Net universe 0 OR 1.
        # Try universe index 0 first (Art-Net 00:0:0), then 1.
        for uni in (0, 1):
            stream_universe(sock, uni, (255, 255, 255), HOLD_SECONDS, f"WHITE u{uni}")
            stream_universe(sock, uni, (0, 0, 0), 1.5, f"OFF u{uni}")
            print()

        # Universe 2 briefly (Art-Net index 1 already covered; also try index 2)
        stream_universe(sock, 2, (0, 255, 0), HOLD_SECONDS, "GREEN u2 (Output 2?)")
        stream_universe(sock, 2, (0, 0, 0), 1.5, "OFF u2")
        print()

        # One more bright red pulse on u0 in case color order / mapping differed
        stream_universe(sock, 0, (255, 0, 0), 2.0, "RED pulse u0")
        stream_universe(sock, 0, (0, 0, 0), 1.0, "OFF u0")

        print()
        print("Done. Watch Output 1 (and briefly Output 2) for white / green / red.")
    finally:
        sock.close()


if __name__ == "__main__":
    main()
