"""Keep both signals in memory. Only persist timing and quality statistics."""

import json
import re
import subprocess
import threading
import time
import urllib.request

import numpy as np

from .correlation import match_audio


def history(profile):
    with urllib.request.urlopen(
        profile.history_url + "?ts=" + str(int(time.time() // 5) * 5), timeout=6
    ) as r:
        return json.load(r)["data"]


class Reference:
    def __init__(self, profile):
        self.url = profile.stream
        self.stop = threading.Event()
        self.blocks = []
        self.error = None

    def run(self):
        req = urllib.request.Request(
            self.url, headers={"Icy-MetaData": "1", "User-Agent": "Mozilla/5.0"}
        )
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                n = int(r.headers["icy-metaint"])
                if not 1024 <= n <= 65536:
                    raise ValueError("Bad ICY interval")
                while not self.stop.is_set() and len(self.blocks) * n < 12000000:
                    raw = r.read(n)
                    size = r.read(1)
                    if not size or len(raw) != n:
                        raise EOFError
                    meta = r.read(16 * size[0]).decode("utf-8", "replace")
                    tags = dict(
                        re.findall(
                            r'(\w+)="([^"]*)"', meta.replace('url="song_spot=', "song_spot=")
                        )
                    )
                    self.blocks.append((time.time(), raw, tags))
        except Exception as exc:
            self.error = exc

    def audio(self):
        if self.error:
            raise self.error
        raw = b"".join(x[1] for x in self.blocks)
        buf = subprocess.check_output(
            [
                "ffmpeg",
                "-loglevel",
                "error",
                "-f",
                "aac",
                "-i",
                "pipe:0",
                "-ar",
                "12000",
                "-ac",
                "1",
                "-f",
                "f32le",
                "pipe:1",
            ],
            input=raw,
            timeout=15,
        )
        # Count ADTS frames at each metadata boundary for variable bitrate audio.
        counts = []
        end = 0
        pos = 0
        count = 0
        for _, block, _ in self.blocks:
            end += len(block)
            while pos + 7 <= end:
                if raw[pos] != 255 or raw[pos + 1] & 0xF6 != 0xF0:
                    raise ValueError("AAC discontinuity")
                length = ((raw[pos + 3] & 3) << 11) + (raw[pos + 4] << 3) + (raw[pos + 5] >> 5)
                if length < 7:
                    raise ValueError("Bad AAC frame")
                if pos + length > end:
                    break
                pos += length
                count += 1
            counts.append(count)
        pcm = np.frombuffer(buf, dtype=np.float32)
        return pcm, np.array(counts) * len(pcm) / (12000 * count)


def estimate(ref, start, fm, rows, profile):
    web, times = ref.audio()
    index, score, sections = match_audio(fm, web, profile.sync.get("narrow", False))
    base = float(np.median([t - x for (t, _, _), x in zip(ref.blocks[3:], times[3:], strict=True)]))
    delay = base + index - start
    print("Web delivery lag (s)", round(delay, 2), flush=True)
    if not 0 < delay < 100:
        raise ValueError("Delay outside calibration window")
    for i, (_, _, tag) in reversed(list(enumerate(ref.blocks))):
        if not tag or i == 0 or times[i] > index + 3:
            continue
        if tag.get("song_spot") not in ("M", "F"):
            break
        for row in rows:
            if str(row["trackId"]) != tag.get("TPID"):
                continue
            # ICY tags can arrive anywhere in the preceding metadata interval.
            boundary = (times[i] + times[i - 1]) / 2
            offset = float(index - boundary - (start - row["startTime"]))
            print("Candidate history offset (s)", round(offset, 2), flush=True)
            if abs(offset) > 25 or index - boundary > row["trackDuration"] - 5:
                continue
            return {
                "station": profile.station,
                "sections": sections,
                "frequency_mhz": profile.frequency,
                "measured_at": round(start),
                "stream_delay_seconds": round(delay, 2),
                "fm_clock_offset_seconds": round(offset, 2),
                "confidence": score,
                "valid_for_seconds": 3600,
            }
    raise ValueError("No fresh matching song boundary")


def measure_local(profile, receive):
    """Use an observed stream transition when station history has stalled."""
    if profile.metadata == "iheart":
        rows = history(profile)
        if rows:
            newest = rows[0]
            age = time.time() - newest["startTime"]
            if age <= newest.get("trackDuration", 0) + 60:
                return measure(profile, receive)
        print("Stale station history. Measuring FM to stream delay only", flush=True)
    return measure_stream(profile, receive)


def measure(profile, receive):
    # Wait for a fresh history entry, avoiding breaks and stream-only ads.
    deadline = time.monotonic() + 480
    ref = Reference(profile)
    worker = threading.Thread(target=ref.run, daemon=True)
    worker.start()
    try:
        while True:
            latest = history(profile)[0]
            age = time.time() - latest["startTime"]
            # Keep a rolling lead-in so delayed publication still includes the tag.
            if (
                0 <= age < 75
                and latest.get("trackDuration", 0) > max(95, age + 55)
                and ref.blocks
                and ref.blocks[0][0] < latest["startTime"] + 18
            ):
                break
            if time.monotonic() > deadline or not worker.is_alive():
                raise TimeoutError("No usable song change")
            time.sleep(5)
        print("New station entry, age", round(age, 1), flush=True)
        time.sleep(max(3, 13 - age))
        if ref.error or not worker.is_alive():
            raise RuntimeError("Reference stream unavailable")
        start, fm = receive(min(110, max(8, latest["trackDuration"] - age - 55)))
        print("Receiver returned. Waiting for stream audio", flush=True)
        # Allow the last sample of the 24 s capture to arrive even at 100 s lag.
        while time.time() - start < 130 and worker.is_alive():
            time.sleep(1)
    finally:
        ref.stop.set()
        worker.join(12)
    if worker.is_alive():
        raise TimeoutError("Stream hung")
    return estimate(ref, start, fm, history(profile), profile)


def measure_stream(profile, receive):
    """Measure transport lag independently of station history."""
    import contextlib
    import shutil

    decoder = shutil.which("ffmpeg")
    if not decoder:
        raise RuntimeError("Missing ffmpeg")
    proc = subprocess.Popen(
        [
            decoder,
            "-nostdin",
            "-loglevel",
            "error",
            "-rw_timeout",
            "10000000",
            "-protocol_whitelist",
            "http,https,tls,tcp,crypto",
            "-i",
            profile.stream,
            "-ac",
            "1",
            "-ar",
            "12000",
            "-f",
            "f32le",
            "pipe:1",
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    )
    blocks = []
    arrived = threading.Event()

    def read():
        while len(blocks) < 1600:
            raw = proc.stdout.read(4800)
            if len(raw) != 4800:
                break
            blocks.append((time.time(), raw))
            if len(blocks) >= 20:
                arrived.set()

    reader = threading.Thread(target=read, daemon=True)
    reader.start()
    try:
        if not arrived.wait(20):
            raise TimeoutError("Stream not ready")
        start, fm = receive(0)
        while time.time() - start < 126 and reader.is_alive():
            time.sleep(0.5)
    finally:
        with contextlib.suppress(ProcessLookupError):
            proc.kill()
        proc.wait(timeout=5)
        reader.join(5)
        proc.stdout.close()
    if reader.is_alive() or len(blocks) < 30:
        raise ValueError("Incomplete reference")
    web = np.frombuffer(b"".join(x[1] for x in blocks), dtype="<f4")
    index, quality, sections = match_audio(fm, web, profile.sync.get("narrow", False))
    base = np.median([t - (i + 1) / 10 for i, (t, _) in enumerate(blocks) if i >= 20])
    delay = float(base + index - start)
    if not 0 < delay <= 100:
        raise ValueError("Invalid delay")
    print("Web delivery lag (s)", round(delay, 2), flush=True)
    return {
        "station": profile.station,
        "frequency_mhz": profile.frequency,
        "confidence": quality,
        "sections": sections,
        "measured_at": round(start),
        "valid_for_seconds": 3600,
        "stream_delay_seconds": round(delay, 2),
    }
