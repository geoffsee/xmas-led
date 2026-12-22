"""One background worker per controller. All clock reads are nonblocking."""

import threading
import time

from .clock import verified
from .remote import fetch


class Scheduler:
    def __init__(self, profile):
        self.profile = profile
        self.live = None
        if profile.provider == "rtl_sdr":
            from .live import LiveFM

            self.live = LiveFM(profile)
        self.reading = None
        self.reading_source = None
        self.enabled = profile.provider != "stream"
        self.start = profile.sync.get("calibrate_on_start", True)
        self.periodic = profile.sync.get("periodic", True)
        self.status = "Ready"
        self.devices = []
        self.busy = False
        self.pending = None
        self.active = False
        self.next_due = 0
        self.next_poll = 0
        self.last_request = -1000
        self.lock = threading.Lock()
        self.wake = threading.Event()

    def sample(self, now):
        if not self.enabled:
            return None
        if self.profile.provider == "manual":
            return {"manual_seconds": self.profile.sync["offset_seconds"]}
        if self.live and self.live.source != self.reading_source:
            return None
        return verified(self.reading, now, self.profile)

    def public(self):
        p = self.profile
        with self.lock:
            return {
                "name": p.name,
                "frequency_mhz": p.frequency,
                "url": p.stream,
                "provider": p.provider,
                "listen": self.live is not None,
                "broadcast": self.live.source if self.live else None,
                "rds": self.live.rds.status() if self.live and self.live.rds else None,
                "checking_hd": bool(self.live and self.live.probing),
                "prefer_hd": bool(self.live and p.sync.get("prefer_hd")),
                "trigger": bool(p.sync.get("trigger")),
                "enabled": self.enabled,
                "busy": self.busy,
                "calibrate_on_start": self.start,
                "periodic": self.periodic,
                "interval_minutes": p.sync.get("interval_minutes", 45),
                "input": p.sync.get("label", p.provider.replace("_", " ")),
                "status": self.status,
                "devices": self.devices,
            }

    def command(self, body):
        action = body.get("action")
        with self.lock:
            if action in ("enabled", "periodic", "calibrate_on_start"):
                value = body.get("value")
                if type(value) is not bool:
                    raise ValueError("Expected a checkbox value")
                if action == "enabled" and value and self.profile.provider == "stream":
                    raise ValueError("Configure a timing provider first")
                setattr(self, "start" if action == "calibrate_on_start" else action, value)
                if action == "enabled":
                    self.active = False
            elif action in ("test", "calibrate", "discover"):
                if self.busy or self.pending or time.monotonic() - self.last_request < 5:
                    raise ValueError("Receiver busy. Try again shortly.")
                if action != "discover" and self.profile.provider in ("stream", "manual"):
                    raise ValueError("No receiver configured")
                self.pending = action
                self.last_request = time.monotonic()
            else:
                raise ValueError("Unknown timing command")
        self.wake.set()

    def task(self, active, now):
        with self.lock:
            if self.busy:
                return None
            action, self.pending = self.pending, None
            active = active and self.enabled and self.profile.provider not in ("stream", "manual")
            interval = self.profile.sync.get("interval_minutes", 45) * 60
            if active and not self.active:
                self.next_due = now if self.start else now + interval
                self.next_poll = now
            starting = active and not self.active
            self.active = active
            if not action and active:
                if (starting and self.start) or (self.periodic and now >= self.next_due):
                    action = "auto"
                elif self.profile.provider == "remote" and now >= self.next_poll:
                    action = "poll"
            if action:
                self.busy = True
                if action != "poll":
                    self.status = {"test": "Testing receiver", "discover": "Finding inputs"}.get(
                        action, "Calibrating"
                    )
                self.next_poll = now + 30
                if action in ("auto", "calibrate"):
                    self.next_due = now + interval
            return action

    def perform(self, action):
        p = self.profile
        if action == "discover":
            from .receivers import discover

            devices = discover()
            with self.lock:
                self.devices = [str(d["name"])[:100] for d in devices]
            return None, f"Found {len(devices)} inputs"
        if p.provider == "remote":
            # Plain GET feeds may be read-only. Triggering is explicitly opt-in.
            force = action in ("auto", "calibrate") and p.sync.get("trigger", False)
            raw = fetch(p.sync, force=force)
            if raw == {}:
                return None, "Waiting for remote calibration"
            message = "Remote timing available" if not force else "Calibration requested"
        else:
            from .receivers import receive

            def capture(seconds=24):
                if self.live:
                    return self.live.capture(seconds)
                return receive(p, seconds)

            if action == "test":
                import numpy as np

                _, audio = capture(3)
                return None, f"Input RMS {np.std(audio):.4f} · peak {np.max(np.abs(audio)):.4f}"
            from .calibration import measure_local

            raw = measure_local(p, lambda wait: capture())
            message = "Calibration complete"
        result = verified(raw, time.time(), p)
        if not result:
            raise ValueError("Invalid timing")
        return result, message

    def run_once(self, active):
        action = self.task(active, time.monotonic())
        if not action:
            return False
        try:
            result, message = self.perform(action)
        except Exception as exc:
            # Device arguments and URLs may contain operator information.
            result = None
            message = f"Timing unavailable ({type(exc).__name__})"
            if isinstance(exc, ModuleNotFoundError):
                message = f"Install optional dependency {exc.name}"
        with self.lock:
            self.busy = False
            self.status = message
            if result:
                previous = self.reading
                if self.live:
                    self.reading_source = self.live.captured_source
                self.reading = result
                if self.profile.provider == "remote" and (
                    not previous or result["measured_at"] != previous["measured_at"]
                ):
                    remaining = self.profile.sync.get("interval_minutes", 45) * 60 - (
                        time.time() - result["measured_at"]
                    )
                    self.next_due = time.monotonic() + max(60, remaining)
            elif action in ("auto", "calibrate") and self.periodic:
                self.next_due = min(self.next_due, time.monotonic() + 600)
        return bool(result) and previous != result
