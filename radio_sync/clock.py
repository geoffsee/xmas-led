"""Validate timing samples and select the position heard on air."""

import math


def verified(data, now, profile):
    if (
        not isinstance(data, dict)
        or data.get("station") != profile.station
        or data.get("frequency_mhz") != profile.frequency
    ):
        return None
    bounds = {
        "confidence": (0.34, 1),
        "valid_for_seconds": (1, 3600),
        "measured_at": (now - 3600, now),
        "stream_delay_seconds": (0.01, 100),
    }
    if data.get("fm_clock_offset_seconds") is not None:
        bounds["fm_clock_offset_seconds"] = (-25, 25)
    if "sections" in data:
        if type(data["sections"]) is not int:
            return None
        bounds["sections"] = (2, 3)
    for key, (lo, hi) in bounds.items():
        val = data.get(key)
        if type(val) not in (int, float) or not lo <= val <= hi:
            return None
    if now - data["measured_at"] >= data["valid_for_seconds"]:
        return None
    return {key: data[key] for key in ("station", "frequency_mhz", *bounds)}


def shifted(track, offset):
    age = track.get("elapsed") if track else None
    if age is None or not math.isfinite(age):
        return None
    result = dict(track, elapsed=round(age + offset, 2))
    duration = result.get("duration") or 0
    if duration > 2000:
        duration /= 1000
    if result["elapsed"] < 0 or (duration and result["elapsed"] > duration + 2):
        return {"title": "Station ID", "artist": "", "track_id": "break"}
    return result


def on_air(track, timing, live=None):
    # A reconnect is not a song boundary. Filler may be stream-only.
    offset = timing.get("fm_clock_offset_seconds")
    if (
        live
        and live.get("station_music")
        and live.get("observed_transition")
        and live.get("elapsed") is not None
        and (offset is None or not track or live["track_id"] != track["track_id"])
    ):
        advanced = live["elapsed"] + timing["stream_delay_seconds"]
        if offset is None or not track or (track.get("elapsed") or 0) + offset > advanced + 10:
            return shifted(live, timing["stream_delay_seconds"])
    if offset is not None:
        return shifted(track, offset)
    return None


def position(profile, history, live, timing, *, following_fm=False):
    """Return the selected track and only the timing actually applied to it."""
    from .station import estimate_stream_time

    # A calibrated history row can identify a real broadcast during filler.
    # Never fall back to the web-only song while the receiver is calibrating.
    if live and live.get("station_music") is False and (following_fm or timing):
        if timing and "fm_clock_offset_seconds" in timing:
            broadcast = shifted(history, timing["fm_clock_offset_seconds"])
            if broadcast:
                return broadcast, timing
        return {"title": "Station ID", "artist": "", "track_id": "break"}, None

    stream = live or (estimate_stream_time(history, profile.stream_delay) if history else None)
    if not timing:
        return stream, None
    if "manual_seconds" in timing:
        track = shifted(stream, timing["manual_seconds"])
    elif profile.metadata == "json" and "fm_clock_offset_seconds" not in timing:
        track = shifted(stream, timing["stream_delay_seconds"])
    else:
        track = on_air(history, timing, live)
    return (track, timing) if track else (stream, None)
