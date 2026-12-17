"""Arrangement playhead with an optional external musical position.

The internal source is the original monotonic arrangement clock. The external
source is a recording position plus a bounded extrapolation since the last
measurement. There is still one playhead: clip resolution and musical seeks
both read :func:`resolve_playhead`.
"""

from __future__ import annotations

from typing import Any

from arrangement import arrangement_length, playhead_time


def fresh_clock() -> dict[str, Any]:
    return {
        "source": "internal",
        # Recording position at ``updated_at``, before ``sync_offset``.
        "position": 0.0,
        "rate": 1.0,
        "confidence": 1.0,
        # Added to the recording position. Positive means the lights run later.
        "sync_offset": 0.0,
        "updated_at": None,
        # Measured followers stop extrapolating after this many seconds of silence.
        # Free-running clocks ignore it.
        "hold_s": 8.0,
        "follow": "free",
    }


def resolve_playhead(arr: dict[str, Any], now: float) -> float:
    """Seconds into the arrangement. Paused transport reports ``offset``."""
    clips = arr.get("clips") or []
    length = arrangement_length(clips)
    loop = bool(arr.get("loop", True))
    offset = float(arr.get("offset") or 0.0)
    if not arr.get("playing"):
        return max(0.0, offset)
    clock = arr.get("clock") if isinstance(arr.get("clock"), dict) else {}
    if str(clock.get("source") or "internal") != "external":
        return playhead_time(
            playing=True,
            t0=arr.get("t0"),
            offset=offset,
            now=now,
            length=length,
            loop=loop,
        )
    position = float(clock.get("position") or 0.0)
    try:
        rate = float(clock.get("rate") if clock.get("rate") is not None else 1.0)
    except (TypeError, ValueError):
        rate = 1.0
    rate = min(2.0, max(0.0, rate))
    sync = float(clock.get("sync_offset") or 0.0)
    updated = clock.get("updated_at")
    if updated is None:
        elapsed = 0.0
    else:
        elapsed = max(0.0, float(now) - float(updated)) * rate
        if str(clock.get("follow") or "free") == "measured":
            hold = float(clock.get("hold_s") or 8.0)
            elapsed = min(elapsed, max(0.0, hold))
    playhead = position + sync + elapsed
    if length <= 0:
        return 0.0
    if playhead < 0:
        playhead = 0.0
    if loop:
        return playhead % length
    return min(playhead, length)


def public_clock(arr: dict[str, Any], now: float) -> dict[str, Any]:
    """Clock fields safe to send to the browser. No monotonic timestamp."""
    clock = arr.get("clock") if isinstance(arr.get("clock"), dict) else {}
    return {
        "source": str(clock.get("source") or "internal"),
        "rate": float(clock.get("rate") or 1.0),
        "confidence": float(clock.get("confidence") or 0.0),
        "sync_offset": float(clock.get("sync_offset") or 0.0),
        "follow": str(clock.get("follow") or "free"),
        "position": resolve_playhead(arr, now),
    }
