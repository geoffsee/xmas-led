"""Optional RadioText decoder for the multiplex already used by analog FM."""

import json
import queue
import re
import subprocess
import threading
import time
from contextlib import contextmanager, suppress


def item(group):
    """Use explicit RT+ fields or an unambiguous song announcement."""
    plus = group.get("radiotext_plus") or {}
    if plus.get("item_running") is False:
        return None
    tags = {t.get("content-type"): t.get("data") for t in plus.get("tags", [])}
    artist = tags.get("item.artist")
    title = tags.get("item.title")
    if not (artist and title):
        text = group.get("radiotext") or ""
        match = re.fullmatch(r"now playing[: ]+(.+?) by (.+)", text.strip(), re.I)
        if not match:
            return None
        title, artist = match.groups()
    if not all(isinstance(v, str) and 1 <= len(v.strip()) <= 64 for v in (title, artist)):
        return None
    return title.strip(), artist.strip()


def key(track):
    return tuple(
        re.sub(r"[^a-z0-9]", "", str(track.get(k, "")).casefold()) for k in ("title", "artist")
    )


def select(rds, track, timing):
    """Use the FM identity early, then switch to the measured playhead on agreement."""
    if not rds:
        return track, timing, False
    if track and key(track) == key(rds):
        return track, timing, True
    # A newer known broadcast must not be replaced by lingering RadioText.
    if track and track.get("elapsed") is not None and track["elapsed"] < rds["elapsed"]:
        return track, timing, False
    return rds, None, True


class RadioText:
    def __init__(self):
        self.lock = threading.Lock()
        self.changed = None
        self.reset()

    def reset(self):
        with self.lock:
            self.track = self.pending = self.text = None
            self.last = self.seen = self.started = 0
            self.groups = 0

    def observe(self, group, now):
        if not group.get("pi") or not group.get("group"):
            return
        song = item(group)
        with self.lock:
            self.groups += 1
            self.last = now
            if group.get("radiotext"):
                self.text = str(group["radiotext"])[:64]
            if (group.get("radiotext_plus") or {}).get("item_running") is False:
                self.track = self.pending = None
                return
            if not song:
                return
            if self.track == song and now - self.seen <= 15:
                self.seen = now
                self.pending = None
                return
            # Require a repeat from the same station before changing a show.
            if (
                not self.pending
                or self.pending[:2] != (group["pi"], song)
                or now - self.pending[2] > 12
            ):
                self.pending = (group["pi"], song, now)
                return
            self.track, self.started, self.seen = song, self.pending[2], now
            self.pending = None
        if self.changed:
            self.changed.set()

    def current(self, now):
        with self.lock:
            if not self.track or now - self.seen > 15 or now - self.started > 600:
                return None
            title, artist = self.track
            return {
                "title": title,
                "artist": artist,
                "track_id": f"rds-{self.started}",
                "elapsed": round(now - self.started, 2),
                "duration": None,
            }

    def status(self):
        with self.lock:
            age = time.monotonic() - self.last
            return {
                "groups": self.groups,
                "locked": bool(self.groups and age < 5),
                "text": self.text if age < 15 else None,
            }

    @contextmanager
    def decode(self):
        self.reset()
        try:
            proc = subprocess.Popen(
                ["redsea", "-r", "250000"],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
            )
        except OSError as exc:
            print(f"RDS unavailable: {exc}", flush=True)
            yield None
            return
        packets = queue.Queue(maxsize=4)
        stop = threading.Event()

        def feed(phase):
            if not stop.is_set():
                with suppress(queue.Full):
                    packets.put_nowait(phase)

        def send():
            import numpy as np

            try:
                while not stop.is_set():
                    try:
                        phase = packets.get(timeout=0.5)
                    except queue.Empty:
                        continue
                    # Each discriminator block lacks one sample at its boundary.
                    pcm = np.empty(len(phase) + 1, dtype="<i2")
                    pcm[0] = 0
                    pcm[1:] = phase * 10000
                    proc.stdin.write(pcm.tobytes())
            except (OSError, ValueError):
                pass
            finally:
                stop.set()

        def receive():
            for line in proc.stdout:
                try:
                    self.observe(json.loads(line), time.monotonic())
                except (ValueError, TypeError, AttributeError):
                    continue
            stop.set()

        threads = [threading.Thread(target=fn, daemon=True) for fn in (send, receive)]
        for thread in threads:
            thread.start()
        try:
            yield feed
        finally:
            stop.set()
            proc.kill()
            proc.wait()
            for thread in threads:
                thread.join(timeout=2)
            proc.stdout.close()
            with suppress(BrokenPipeError):
                proc.stdin.close()
            self.reset()
