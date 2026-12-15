"""Sunrise / sunset (NOAA-style) for a lat/lon/date in a given timezone."""

from __future__ import annotations

import math
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo


def _sin(deg: float) -> float:
    return math.sin(math.radians(deg))


def _cos(deg: float) -> float:
    return math.cos(math.radians(deg))


def _tan(deg: float) -> float:
    return math.tan(math.radians(deg))


def _asin(x: float) -> float:
    return math.degrees(math.asin(max(-1.0, min(1.0, x))))


def _acos(x: float) -> float:
    return math.degrees(math.acos(max(-1.0, min(1.0, x))))


def sun_times(
    day: date,
    latitude: float,
    longitude: float,
    tz_name: str,
) -> tuple[datetime, datetime]:
    """
    Return (sunrise, sunset) as timezone-aware datetimes for local tz.

    Uses a compact NOAA solar-noon / hour-angle approximation.
    Accurate to a few minutes — enough for holiday lighting schedules.
    """
    tz = ZoneInfo(tz_name)
    # Day-of-year
    n = day.timetuple().tm_yday

    # Fractional year (radians) — approx at noon
    gamma = (2.0 * math.pi / 365.0) * (n - 1 + (12 - 12) / 24.0)

    # Equation of time (minutes) and solar declination (degrees)
    eq_time = 229.18 * (
        0.000075
        + 0.001868 * math.cos(gamma)
        - 0.032077 * math.sin(gamma)
        - 0.014615 * math.cos(2 * gamma)
        - 0.040849 * math.sin(2 * gamma)
    )
    decl = (
        0.006918
        - 0.399912 * math.cos(gamma)
        + 0.070257 * math.sin(gamma)
        - 0.006758 * math.cos(2 * gamma)
        + 0.000907 * math.sin(2 * gamma)
        - 0.002697 * math.cos(3 * gamma)
        + 0.00148 * math.sin(3 * gamma)
    )
    decl = math.degrees(decl)

    # Zenith for geometric sunrise/set with refraction (~90°50')
    zenith = 90.833
    lat = latitude

    cos_ha = (_cos(zenith) - _sin(lat) * _sin(decl)) / (_cos(lat) * _cos(decl))
    if cos_ha >= 1.0:
        # Sun never rises (polar night) — treat as always "night" window empty
        midnight = datetime.combine(day, time(0, 0), tzinfo=tz)
        return midnight, midnight
    if cos_ha <= -1.0:
        # Sun never sets (polar day) — no night lighting
        midnight = datetime.combine(day, time(0, 0), tzinfo=tz)
        return midnight, midnight

    ha = _acos(cos_ha)  # degrees

    # Solar noon in minutes from UTC midnight, then +/- hour angle
    lng_hour = longitude / 15.0
    solar_noon_utc_min = 720 - 4 * longitude - eq_time

    rise_utc_min = solar_noon_utc_min - ha * 4.0
    set_utc_min = solar_noon_utc_min + ha * 4.0

    def utc_minutes_to_local(mins: float) -> datetime:
        # Normalize to [0, 1440)
        m = mins % 1440
        base = datetime(day.year, day.month, day.day, tzinfo=timezone.utc)
        return (base + timedelta(minutes=m)).astimezone(tz)

    return utc_minutes_to_local(rise_utc_min), utc_minutes_to_local(set_utc_min)


def lighting_window(
    now: datetime,
    latitude: float,
    longitude: float,
    tz_name: str,
    on_offset_minutes: float = -20,
    off_offset_minutes: float = 20,
) -> tuple[bool, datetime, datetime, datetime, datetime]:
    """
    Night lighting window: ON at yesterday/today sunset+on_offset,
    OFF at today/tomorrow sunrise+off_offset.

    Returns (active, window_on, window_off, sunrise_today, sunset_today).
    """
    tz = ZoneInfo(tz_name)
    now = now.astimezone(tz)
    today = now.date()
    yesterday = today - timedelta(days=1)
    tomorrow = today + timedelta(days=1)

    rise_today, set_today = sun_times(today, latitude, longitude, tz_name)
    rise_tom, _ = sun_times(tomorrow, latitude, longitude, tz_name)
    _, set_yest = sun_times(yesterday, latitude, longitude, tz_name)

    on_off = timedelta(minutes=on_offset_minutes)
    off_off = timedelta(minutes=off_offset_minutes)

    # Current night started at previous sunset
    if now >= set_today + on_off:
        window_on = set_today + on_off
        window_off = rise_tom + off_off
    else:
        window_on = set_yest + on_off
        window_off = rise_today + off_off

    active = window_on <= now < window_off
    return active, window_on, window_off, rise_today, set_today
