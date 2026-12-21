"""Receive HD1 from the configured RTL-SDR, with bounded acquisition time."""

import ctypes
import os
import select
import subprocess
import time
from ctypes.util import find_library


def device_index(profile):
    serial = profile.sync.get("device", {}).get("serial")
    if not serial:
        return 0
    library = find_library("rtlsdr")
    if not library:
        raise RuntimeError("Missing librtlsdr")
    index = ctypes.CDLL(library).rtlsdr_get_index_by_serial(str(serial).encode())
    if index < 0:
        raise RuntimeError("Configured receiver unavailable")
    return index


def decode(pipe):
    """Read 250 ms of signed stereo PCM at a time. HD packets arrive in bursts."""
    import numpy as np
    from scipy.signal import resample_poly

    size = 44100
    deadline = time.monotonic() + 12
    pending = bytearray()
    good = []
    stamp = None
    quiet = 0
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0 or not select.select([pipe], [], [], remaining)[0]:
            raise TimeoutError("HD1 audio timeout")
        data = os.read(pipe.fileno(), size - len(pending))
        if not data:
            raise RuntimeError("HD1 decoder stopped")
        pending.extend(data)
        if len(pending) < size:
            continue
        pcm = np.frombuffer(pending, dtype="<i2").astype(np.float32).reshape(-1, 2)
        pending.clear()
        mono = pcm.mean(axis=1) / 32768
        quiet = quiet + 1 if mono.std() < 0.0001 else 0
        if stamp is None:
            if quiet:
                good.clear()
                continue
            good.append(mono)
            if len(good) < 8:
                continue
            stamp = time.time() - len(good) / 4
        else:
            if quiet >= 12 or abs(time.time() - stamp) > 4:
                raise RuntimeError("HD1 lost audio or clock")
            good.append(mono)
        deadline = time.monotonic() + 4
        for audio in good:
            yield stamp, resample_poly(audio, 40, 147)
            stamp += 0.25
        good.clear()


def hd_blocks(profile):
    # Program zero is the station's primary digital broadcast.
    command = [
        "nrsc5",
        "-q",
        "-d",
        str(device_index(profile)),
        "-o",
        "-",
        "-t",
        "raw",
        str(profile.frequency),
        "0",
    ]
    with subprocess.Popen(command, stdout=subprocess.PIPE, bufsize=0) as proc:
        try:
            yield from decode(proc.stdout)
        finally:
            proc.kill()
