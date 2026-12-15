#!/usr/bin/env python3
"""Minimal sACN / E1.31 lighting test for DMXking LeDMX4 PRO."""

from __future__ import annotations

import socket
import struct
import time
import uuid

TARGET_IP = "192.168.1.50"
SACN_PORT = 5568
PIXEL_COUNT = 20
CHANNELS = PIXEL_COUNT * 3
HOLD_SECONDS = 4.0
REFRESH_HZ = 20
PRIORITY = 100
CID = uuid.UUID("c0ffee00-dead-beef-cafe-001122334455").bytes
SOURCE_NAME = b"xmas-led-test".ljust(64, b"\x00")


def build_sacn(universe: int, data: bytes, sequence: int) -> bytes:
    """Build a full E1.31 Data Packet (Root + Framing + DMP)."""
    dmx = bytes([0]) + data  # start code 0 + slots
    property_value_count = len(dmx)
    # DMP PDU length field includes itself from flags/length onward
    dmp_pdu_len = 10 + property_value_count  # 0x02 + length(2 already in flags) wait:
    # DMP layer: Flags+Length(2) + Vector(1) + AddrType(1) + FirstPropAddr(2)
    #            + AddrInc(2) + PropValCnt(2) + startcode+data
    dmp_length = 11 + property_value_count  # bytes from Flags through end
    framing_length = 77 + dmp_length  # framing Flags through end (incl DMP)
    root_length = 22 + framing_length  # root Flags through end

    # --- Root Layer ---
    packet = b"\x00\x10\x00\x00"  # preamble / postamble sizes
    packet += b"ASC-E1.17\x00\x00\x00"  # ACN packet identifier
    packet += struct.pack(">H", 0x7000 | root_length)
    packet += struct.pack(">I", 0x00000004)  # VECTOR_ROOT_E131_DATA
    packet += CID

    # --- Framing Layer ---
    packet += struct.pack(">H", 0x7000 | framing_length)
    packet += struct.pack(">I", 0x00000002)  # VECTOR_E131_DATA_PACKET
    packet += SOURCE_NAME
    packet += struct.pack(">B", PRIORITY)
    packet += b"\x00\x00"  # sync address
    packet += struct.pack(">B", sequence & 0xFF)
    packet += b"\x00"  # options
    packet += struct.pack(">H", universe)

    # --- DMP Layer ---
    packet += struct.pack(">H", 0x7000 | dmp_length)
    packet += b"\x02"  # VECTOR_DMP_SET_PROPERTY
    packet += b"\xa1"  # address type & data type
    packet += b"\x00\x00"  # first property address
    packet += b"\x00\x01"  # address increment
    packet += struct.pack(">H", property_value_count)
    packet += dmx
    return packet


def solid_rgb(r: int, g: int, b: int, pixels: int = PIXEL_COUNT) -> bytes:
    return bytes([r, g, b] * pixels)


def stream_universe(
    sock: socket.socket,
    universe: int,
    color: tuple[int, int, int],
    duration: float,
    label: str,
    sequence_start: int,
) -> int:
    r, g, b = color
    payload = solid_rgb(r, g, b)
    interval = 1.0 / REFRESH_HZ
    frames = max(1, int(duration * REFRESH_HZ))
    seq = sequence_start
    print(
        f"[sACN] {label}: universe={universe} -> {TARGET_IP}:{SACN_PORT} "
        f"RGB=({r},{g},{b}) pixels={PIXEL_COUNT} channels={CHANNELS} "
        f"for {duration:.1f}s @ {REFRESH_HZ}Hz"
    )
    for _ in range(frames):
        packet = build_sacn(universe, payload, seq)
        sock.sendto(packet, (TARGET_IP, SACN_PORT))
        seq = (seq + 1) & 0xFF
        time.sleep(interval)
    return seq


def main() -> None:
    print(f"sACN / E1.31 pixel test -> {TARGET_IP}:{SACN_PORT}")
    print(f"Lighting first {PIXEL_COUNT} RGB pixels (channels 1–{CHANNELS})")
    print()

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        # Probe with one packet (no reply expected for unicast sACN data)
        probe = build_sacn(1, solid_rgb(0, 0, 0), 0)
        sock.sendto(probe, (TARGET_IP, SACN_PORT))
        print(f"[sACN] Probe packet sent ({len(probe)} bytes); no reply expected")
        print()

        seq = 1
        for uni in (1, 2):
            seq = stream_universe(sock, uni, (255, 255, 255), HOLD_SECONDS, f"WHITE u{uni}", seq)
            seq = stream_universe(sock, uni, (0, 0, 0), 1.5, f"OFF u{uni}", seq)
            print()

        seq = stream_universe(sock, 1, (255, 0, 0), 2.0, "RED pulse u1", seq)
        seq = stream_universe(sock, 1, (0, 0, 0), 1.0, "OFF u1", seq)

        print()
        print("Done. Watch Output 1 / Output 2 for white then red.")
    finally:
        sock.close()


if __name__ == "__main__":
    main()
