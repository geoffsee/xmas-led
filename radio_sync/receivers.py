"""Optional local receive-only sources. No drivers imported by the web server."""

import time
from contextlib import contextmanager


def discover():
    result = []
    try:
        import sounddevice as sd

        result.extend(
            {"provider": "audio_input", "device": i, "name": str(d["name"])}
            for i, d in enumerate(sd.query_devices())
            if d["max_input_channels"]
        )
    except (ImportError, OSError, RuntimeError):
        pass
    try:
        import SoapySDR as soap

        for device in soap.Device.enumerate():
            info = dict(device)
            driver = info.get("driver")
            result.append(
                {
                    "provider": "rtl_sdr" if driver == "rtlsdr" else "soapy_sdr",
                    "device": {k: info[k] for k in ("driver", "serial") if k in info},
                    "name": info.get("label", driver),
                }
            )
    except (ImportError, OSError, RuntimeError):
        pass
    return result


@contextmanager
def sdr(profile):
    import SoapySDR as soap

    settings = profile.sync
    args = dict(settings.get("device", {}))
    if profile.provider == "rtl_sdr":
        args["driver"] = "rtlsdr"
    rx = soap.SOAPY_SDR_RX
    # Debian's SoapySDR bindings can misread a plain dict as a device list.
    # Use the native string map where available, including for numeric serials.
    if hasattr(soap, "SoapySDRKwargs"):
        selector = soap.SoapySDRKwargs()
        for key, value in args.items():
            selector[key] = str(value)
    else:
        selector = args
    device = soap.Device(selector)
    channel = settings.get("channel", 0)
    if channel >= device.getNumChannels(rx):
        raise ValueError("Missing RX channel")
    device.setSampleRate(rx, channel, 2000000)
    if abs(device.getSampleRate(rx, channel) - 2000000) > 1:
        raise ValueError("Unsupported sample rate")
    device.setFrequency(rx, channel, profile.frequency * 1e6 - 250000)
    if device.hasGainMode(rx, channel):
        device.setGainMode(rx, channel, False)
    stream = device.setupStream(rx, soap.SOAPY_SDR_CF32, [channel])
    try:
        if device.activateStream(stream) < 0:
            raise RuntimeError("Receiver busy")
        try:
            # Some receivers restore their previous gain during activation.
            if device.hasGainMode(rx, channel):
                device.setGainMode(rx, channel, False)
            device.setGain(rx, channel, settings.get("gain_db", 30))
            yield device, stream
        finally:
            device.deactivateStream(stream)
    finally:
        device.closeStream(stream)


def read_iq(device, stream, count):
    import numpy as np

    samples = np.empty(count, np.complex64)
    pos = 0
    until = time.monotonic() + 4
    while pos < len(samples):
        result = device.readStream(
            stream, [samples[pos:]], min(65536, len(samples) - pos), timeoutUs=1000000
        )
        if result.ret <= 0 or time.monotonic() > until:
            raise RuntimeError("SDR read failed")
        pos += result.ret
    return samples


def capture_sdr(profile, seconds):
    from concurrent.futures import ThreadPoolExecutor

    from .correlation import demod_iq

    stamps = []
    jobs = []
    # Drain the USB stream continuously, bounding the decoding backlog.
    with ThreadPoolExecutor(max_workers=1) as pool, sdr(profile) as (device, stream):
        for i in range(seconds + 1):
            samples = read_iq(device, stream, 2000000)
            if i:
                stamps.append(time.time() - i)
                if len(jobs) >= 2 and not jobs[-2].done():
                    raise RuntimeError("SDR decoder too slow")
                if jobs and jobs[-1].done():
                    jobs[-1].result()
                jobs.append(pool.submit(demod_iq, samples, profile.sync.get("narrow", False)))
    chunks = [job.result() for job in jobs]
    return combine(stamps, chunks)


def capture_audio(profile, seconds):
    import numpy as np
    import sounddevice as sd
    from scipy.signal import resample_poly

    device = profile.sync.get("device")
    if device == "default":
        device = None
    rate = int(sd.query_devices(device, "input")["default_samplerate"])
    chunks = []
    stamps = []
    with sd.InputStream(device=device, samplerate=rate, channels=1, dtype="float32") as source:
        for i in range(seconds):
            buf, overflow = source.read(rate)
            if overflow:
                raise RuntimeError("Audio input overflow")
            stamps.append(time.time() - i - 1 - source.latency)
            chunks.append(resample_poly(np.asarray(buf[:, 0]), 12000, rate))
    return combine(stamps, chunks)


def combine(stamps, chunks):
    import numpy as np

    if max(stamps) - min(stamps) > 0.4:
        raise ValueError("Unstable input clock")
    audio = np.concatenate(chunks)
    if not np.isfinite(audio).all() or np.std(audio) < 1e-5:
        raise ValueError("No signal")
    return float(np.median(stamps)), audio


def receive(profile, seconds=24):
    if profile.provider == "audio_input":
        return capture_audio(profile, seconds)
    if profile.provider in ("rtl_sdr", "soapy_sdr"):
        return capture_sdr(profile, seconds)
    raise ValueError("Not a local receiver")
