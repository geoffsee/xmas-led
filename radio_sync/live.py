"""One receive stream shared by local calibration and dashboard listeners."""

import subprocess
import threading
import time
from collections import deque
from contextlib import closing, contextmanager, nullcontext

from .receivers import combine, read_iq, sdr


def blocks(profile, multiplex=None):
    """Drain USB continuously while the previous quarter second is decoded."""
    from concurrent.futures import ThreadPoolExecutor

    from .correlation import demod_iq

    narrow = profile.sync.get("narrow", False)
    with ThreadPoolExecutor(max_workers=1) as pool, sdr(profile) as (device, stream):
        pending = None
        warmup = 4
        while True:
            samples = read_iq(device, stream, 500000)
            if warmup:
                warmup -= 1
                continue
            stamp = time.time() - 0.25
            previous = pending
            # A brief fade must not tear down the stream. Calibration still
            # requires independent matching sections and a unique audio peak.
            pending = (
                stamp,
                pool.submit(demod_iq, samples, narrow, check_carrier=False, multiplex=multiplex),
            )
            if previous:
                yield previous[0], previous[1].result(timeout=0.25)


class LiveFM:
    def __init__(self, profile):
        self.profile = profile
        self.changed = threading.Condition()
        self.recent = deque(maxlen=24)
        self.users = 0
        self.worker = None
        self.closing = False
        self.error = None
        self.sequence = 0
        self.slots = threading.BoundedSemaphore(4)
        self.source = None
        self.captured_source = None
        self.rds = None
        if profile.sync.get("rds"):
            from .rds import RadioText

            self.rds = RadioText()
        self.next_hd_probe = 0
        self.probing = False

    def _sources(self):
        if self.profile.sync.get("prefer_hd") and time.monotonic() >= self.next_hd_probe:
            from .hd import hd_blocks

            self.probing = True
            try:
                with closing(hd_blocks(self.profile)) as digital:
                    for stamp, audio in digital:
                        self.probing = False
                        yield "HD1", stamp, audio
            except (OSError, RuntimeError) as exc:
                self.next_hd_probe = time.monotonic() + 600
                print(f"HD1 unavailable ({exc}). Using analog FM.", flush=True)
            finally:
                self.probing = False
        with self.rds.decode() if self.rds else nullcontext() as feed:
            analog = blocks(self.profile, feed) if feed else blocks(self.profile)
            with closing(analog):
                for stamp, audio in analog:
                    yield "Analog FM", stamp, audio

    def _run(self):
        try:
            with closing(self._sources()) as source:
                for mode, stamp, audio in source:
                    with self.changed:
                        if not self.users:
                            self.closing = True
                            break
                        self.sequence += 1
                        self.source = mode
                        self.recent.append((mode, stamp, audio))
                        self.changed.notify_all()
        except Exception as exc:
            with self.changed:
                self.error = f"{type(exc).__name__}: {exc}"
                print(f"FM input stopped ({self.error})", flush=True)
        finally:
            with self.changed:
                self.worker = None
                self.closing = False
                self.recent.clear()
                self.changed.notify_all()

    @contextmanager
    def subscribe(self):
        with self.changed:
            self.changed.wait_for(lambda: not self.closing)
            self.users += 1
            if self.worker is None:
                self.error = None
                self.worker = threading.Thread(target=self._run, name="fm-input", daemon=False)
                self.worker.start()
            worker = self.worker
            cursor = self.sequence

        def read():
            nonlocal cursor
            with self.changed:
                if not self.changed.wait_for(
                    lambda: self.worker is not worker or self.sequence > cursor, timeout=22
                ):
                    raise TimeoutError("No FM audio")
                if self.worker is not worker:
                    raise RuntimeError(self.error or "FM input stopped")
                behind = self.sequence - cursor
                if behind > len(self.recent):
                    raise RuntimeError("FM audio overrun")
                cursor += 1
                return self.recent[-behind]

        try:
            yield read
        finally:
            with self.changed:
                self.users -= 1

    def capture(self, seconds=24):
        stamps, chunks = [], []
        source = None
        with self.subscribe() as read:
            for i in range(seconds * 4):
                mode, stamp, chunk = read()
                if source and mode != source:
                    raise RuntimeError("Broadcast changed during measurement")
                source = mode
                stamps.append(stamp - i / 4)
                chunks.append(chunk)
        self.captured_source = source
        return combine(stamps, chunks)

    def mp3(self):
        """Bound slow clients independently so they never stall USB or calibration."""
        if not self.slots.acquire(blocking=False):
            raise RuntimeError("Listener limit reached")
        try:
            with self.subscribe() as read:
                yield from encode(read)
        finally:
            self.slots.release()


def encode(read):
    import numpy as np

    command = [
        "ffmpeg",
        "-nostdin",
        "-loglevel",
        "error",
        "-probesize",
        "32",
        "-analyzeduration",
        "1",
        "-f",
        "f32le",
        "-ar",
        "12000",
        "-ac",
        "1",
        "-i",
        "pipe:0",
        "-af",
        "lowpass=f=4600,volume=1.5",
        "-ar",
        "24000",
        "-c:a",
        "libmp3lame",
        "-b:a",
        "64k",
        "-flush_packets",
        "1",
        "-write_xing",
        "0",
        "-id3v2_version",
        "0",
        "-f",
        "mp3",
        "pipe:1",
    ]
    stop = threading.Event()
    with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:

        def feed():
            try:
                with proc.stdin:
                    while not stop.is_set():
                        _, _, audio = read()
                        proc.stdin.write(np.asarray(audio, dtype="<f4").tobytes())
                        proc.stdin.flush()
            except (OSError, RuntimeError):
                pass

        feeder = threading.Thread(target=feed, daemon=True)
        feeder.start()
        try:
            while data := proc.stdout.read1(4096):
                yield data
        finally:
            stop.set()
            proc.kill()
            feeder.join(timeout=13)
