"""Compatibility imports for callers using the original station API."""

from radio_sync.station import (
    TRACK_HISTORY,
    StreamClock,
    estimate_stream_time,
    fetch_current,
    parse_history,
    parse_icy,
    stream_tags,
)

__all__ = [
    "TRACK_HISTORY",
    "StreamClock",
    "estimate_stream_time",
    "fetch_current",
    "parse_history",
    "parse_icy",
    "stream_tags",
]
