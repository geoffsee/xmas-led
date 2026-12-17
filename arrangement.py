"""Arrangement helpers. One shared timeline, one lane per port/universe."""

from __future__ import annotations

from typing import Any

MIN_DURATION = 1.0
DEFAULT_DURATION = 30.0


def _clip_color(value: Any) -> list[int] | None:
    """RGB list, or None when the clip has no tint override."""
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        return None
    try:
        channels = [int(channel) for channel in value]
    except (TypeError, ValueError):
        return None
    if any(channel < 0 or channel > 255 for channel in channels):
        return None
    return channels


def arrangement_length(clips: list[dict[str, Any]]) -> float:
    """End time of the last clip (seconds), or 0 if empty."""
    if not clips:
        return 0.0
    return max(float(c["start"]) + float(c["duration"]) for c in clips)


def normalize_clips(
    clips: list[Any] | None,
    *,
    allowed_modes: set[str] | frozenset[str] | tuple[str, ...],
    min_duration: float = MIN_DURATION,
) -> list[dict[str, Any]]:
    """Sort, clamp, drop unknown modes, and reject overlapping clips.

    Overlaps are resolved by keeping earlier clips (by start, then id) and
    dropping any later clip that intersects an already-accepted one.
    """
    if not clips:
        return []
    allowed = set(allowed_modes)
    cleaned: list[dict[str, Any]] = []
    for raw in clips:
        if not isinstance(raw, dict):
            continue
        mode = str(raw.get("mode", "")).lower()
        if mode not in allowed:
            continue
        try:
            start = float(raw.get("start", 0.0))
            duration = float(raw.get("duration", DEFAULT_DURATION))
        except (TypeError, ValueError):
            continue
        start = max(0.0, start)
        duration = max(min_duration, duration)
        port = str(raw.get("port") or "1")
        if port not in ("1", "2"):
            port = "1"
        cid = str(raw.get("id") or f"{mode}-{port}-{start:.3f}-{duration:.3f}")
        item: dict[str, Any] = {
            "id": cid,
            "mode": mode,
            "port": port,
            "start": start,
            "duration": duration,
        }
        # Optional musical parameters. Manual clips omit them.
        # ``speed`` is a multiplier on the fader, not a replacement for it.
        if "speed" in raw:
            try:
                speed = float(raw["speed"])
            except (TypeError, ValueError):
                speed = 0.0
            if 0.1 <= speed <= 3.0:
                item["speed"] = speed
        color = _clip_color(raw.get("color"))
        if color is not None:
            item["color"] = color
        cleaned.append(item)
    cleaned.sort(key=lambda c: (c["port"], c["start"], c["id"]))
    accepted: list[dict[str, Any]] = []
    for clip in cleaned:
        end = clip["start"] + clip["duration"]
        overlaps = False
        for prev in accepted:
            if prev["port"] != clip["port"]:
                continue
            prev_end = prev["start"] + prev["duration"]
            # Touching endpoints OK; true overlap rejected on the same lane.
            if clip["start"] < prev_end and end > prev["start"]:
                overlaps = True
                break
        if not overlaps:
            accepted.append(clip)
    accepted.sort(key=lambda c: (c["start"], c["port"], c["id"]))
    return accepted


def resolve_clip(
    clips: list[dict[str, Any]],
    t: float,
    *,
    loop: bool = True,
    port: str | None = None,
) -> dict[str, Any] | None:
    """Return the clip covering arrangement time ``t``.

    Loop length is the whole arrangement so both universe lanes stay locked.
    ``port`` limits the search to that lane ("1" or "2").
    """
    if not clips:
        return None
    length = arrangement_length(clips)
    if length <= 0:
        return None
    if t < 0:
        t = 0.0
    if loop:
        t = t % length
    elif t >= length:
        return None
    pool = clips
    if port is not None:
        want = str(port)
        pool = [c for c in clips if str(c.get("port", "1")) == want]
    for clip in pool:
        start = float(clip["start"])
        end = start + float(clip["duration"])
        if start <= t < end:
            return clip
    return None


def playhead_time(
    *,
    playing: bool,
    t0: float | None,
    offset: float,
    now: float,
    length: float,
    loop: bool,
) -> float:
    """Absolute seconds into the arrangement for UI / resolve."""
    if not playing or t0 is None:
        return max(0.0, float(offset))
    elapsed = max(0.0, now - float(t0)) + float(offset)
    if length <= 0:
        return 0.0
    if loop:
        return elapsed % length
    return min(elapsed, length)
