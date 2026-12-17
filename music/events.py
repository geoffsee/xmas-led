"""Short musical accents that ride on top of section clips.

Accents are not arrangement clips. They can be shorter than the one-second
clip minimum, and the timeline editor does not have to place them by hand.
"""

from __future__ import annotations

import itertools
from typing import Any

MIN_ACCENT = 0.05
MAX_ACCENT = 0.4
MIN_GAP = 0.12


def normalize_events(raw: list[Any] | None) -> list[dict[str, Any]]:
    if not raw:
        return []
    cleaned: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        if str(item.get("kind") or "accent") != "accent":
            continue
        try:
            start = float(item.get("start", 0.0))
            duration = float(item.get("duration", MIN_ACCENT))
            speed = float(item.get("speed", 1.0))
        except (TypeError, ValueError):
            continue
        if start < 0:
            continue
        duration = min(MAX_ACCENT, max(MIN_ACCENT, duration))
        speed = min(2.2, max(1.0, speed))
        port = str(item.get("port") or "both")
        if port not in ("1", "2", "both"):
            port = "both"
        cleaned.append(
            {
                "id": str(item.get("id") or f"accent-{start:.3f}"),
                "kind": "accent",
                "port": port,
                "start": round(start, 4),
                "duration": round(duration, 4),
                "speed": round(speed, 4),
            }
        )
    cleaned.sort(key=lambda event: (event["start"], event["port"], event["id"]))
    return cleaned


def accent_speed(events: list[dict[str, Any]], playhead: float, port: str) -> float:
    """Combined speed multiplier for accents covering ``playhead`` on ``port``."""
    speed = 1.0
    for event in events:
        if event.get("port") not in (port, "both"):
            continue
        start = float(event["start"])
        end = start + float(event["duration"])
        if start <= playhead < end:
            speed *= float(event.get("speed") or 1.0)
    return min(2.2, speed)


def validate_events(events: list[dict[str, Any]]) -> list[str]:
    """Reject accent patterns that would read as a strobe."""
    errors: list[str] = []
    for port in ("1", "2"):
        starts = sorted(
            float(event["start"])
            for event in events
            if event.get("port") in (port, "both")
        )
        for earlier, later in itertools.pairwise(starts):
            if later - earlier < MIN_GAP:
                errors.append(f"accents on port {port} are closer than {MIN_GAP:.2f}s")
                break
    return errors
