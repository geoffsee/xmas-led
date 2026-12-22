"""Validate trusted, file-based station and receiver configuration."""

import math
from dataclasses import dataclass
from urllib.parse import urlsplit


def number(value, low, high):
    if type(value) not in (int, float) or not math.isfinite(value) or not low <= value <= high:
        raise ValueError(f"Expected a number between {low} and {high}")
    return value


def url(value, secure=False):
    parts = urlsplit(value)
    if not parts.hostname or parts.scheme not in (("https",) if secure else ("https", "http")):
        raise ValueError("Invalid radio URL")
    if parts.username or parts.password or parts.fragment:
        raise ValueError("Do not embed credentials or fragments in radio URLs")
    return value


@dataclass(frozen=True)
class Profile:
    name: str
    station: str
    stream: str
    frequency: float | None
    metadata: str
    history_url: str
    fields: dict
    stream_delay: float
    sync: dict

    @property
    def provider(self):
        return self.sync.get("provider", "stream")

    @classmethod
    def read(cls, config):
        name = config["name"].strip()
        station = config.get("id", name).strip()
        if not name or not station:
            raise ValueError("Missing station identity")
        stream = url(config["stream_url"])
        frequency = config.get("frequency_mhz")
        if frequency is not None:
            number(frequency, 64, 108)
        metadata = config.get("metadata", {})
        kind = metadata.get("provider", "icy")
        fields = metadata.get("fields", {})
        history = ""
        if kind == "iheart":
            station_id = str(metadata["station_id"])
            if not station_id.isdecimal():
                raise ValueError("Invalid iHeart ID")
            history = f"https://api.iheart.com/api/v3/live-meta/stream/{station_id}/trackHistory"
        elif kind == "json":
            history = url(metadata["url"])
            if not isinstance(fields, dict) or not all(isinstance(v, str) for v in fields.values()):
                raise ValueError("Invalid metadata mapping")
        elif kind != "icy":
            raise ValueError("Unknown station metadata provider")
        sync = dict(config.get("sync", {}))
        provider = sync.get("provider", "stream")
        if provider not in ("stream", "manual", "remote", "audio_input", "rtl_sdr", "soapy_sdr"):
            raise ValueError("Unknown radio timing provider")
        if provider in ("rtl_sdr", "soapy_sdr", "remote") and frequency is None:
            raise ValueError("Receiver needs frequency_mhz")
        if provider == "remote":
            url(sync["url"], secure=True)
            if bool(sync.get("cert")) != bool(sync.get("key")):
                raise ValueError("Incomplete TLS identity")
        if provider == "manual":
            number(sync["offset_seconds"], -120, 120)
        number(sync.get("interval_minutes", 45), 1, 60)
        number(sync.get("gain_db", 30), 0, 100)
        if type(sync.get("channel", 0)) is not int or sync.get("channel", 0) < 0:
            raise ValueError("Invalid RX channel")
        if sync.get("fallback", "stream") != "stream":
            raise ValueError("Only stream fallback is supported")
        if provider in ("soapy_sdr", "rtl_sdr") and not isinstance(sync.get("device", {}), dict):
            raise ValueError("Expected a SoapySDR device mapping")
        for key in ("calibrate_on_start", "periodic", "trigger", "narrow", "prefer_hd", "rds"):
            if type(sync.get(key, True)) is not bool:
                raise ValueError("Expected boolean")
        return cls(
            name,
            station,
            stream,
            frequency,
            kind,
            history,
            fields,
            number(metadata.get("stream_delay_seconds", 0), 0, 120),
            sync,
        )
