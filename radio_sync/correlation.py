"""Receive wideband FM and compare amplitude changes in independent audio bands."""

import numpy as np
from scipy import signal


class NoCarrier(ValueError):
    pass


def demod(raw):
    # The tuner sits 250 kHz below the carrier. Mix FM down and low-pass
    # before phase discrimination to reject neighboring channels and DC.
    iq = np.frombuffer(raw, dtype=np.int16).astype(np.float32).view(np.complex64)
    return demod_iq(iq)


def demod_iq(iq, narrow=False, *, check_carrier=True, multiplex=None):
    iq = iq.copy()
    osc = np.exp(-2j * np.pi * np.arange(8) / 8).astype(np.complex64)
    iq.reshape(-1, 8)[:] *= osc
    channel = signal.resample_poly(iq, 1, 8)
    if not np.any(channel):
        raise ValueError("No receiver samples")
    phase = np.angle(channel[1:] * channel[:-1].conj())
    if multiplex is not None:
        # The 57 kHz RDS subcarrier is lost in the narrow and mono filters.
        multiplex(phase)
    # With no carrier, the phase difference is nearly uniform over +/- pi.
    # Require excess audio-band energy when the discriminator is this noisy.
    if check_carrier and np.std(phase) > 1.55:
        _, power = signal.welch(phase, 250000, nperseg=2500)
        if power[3:50].mean() < 2 * power[155:180].mean() + 1e-12:
            raise NoCarrier("No usable FM carrier")
    if narrow:
        # Suppress wideband noise and downweight phase jumps during fades.
        # Keep the carrier check above on the original channel.
        lowpass = signal.butter(6, 40000, fs=250000, output="sos")
        filtered = signal.sosfilt(lowpass, channel)
        delta = filtered[1:] * filtered[:-1].conj()
        power = np.abs(delta)
        phase = delta.imag / (power + 0.3 * power.mean() + 1e-20)
    mono = signal.resample_poly(phase, 6, 125)
    return signal.lfilter([0.67], [1, -0.33], mono)


def features(x):
    # 10 ms frames, spectral flux with local normalization for FM processing.
    x = x[: len(x) // 120 * 120].reshape(-1, 120)
    fft = np.abs(np.fft.rfft(x * np.hanning(120), axis=1))
    bands = np.stack(
        [
            np.linalg.norm(fft[:, a:b], axis=1)
            for a, b in [(1, 3), (3, 6), (6, 10), (10, 16), (16, 25), (25, 36), (36, 49)]
        ]
    )
    z = np.log(bands + np.mean(bands, axis=1, keepdims=True) * 0.03 + 1e-8)
    z = signal.lfilter([1, -1], [1, -0.85], z - z[:, :1], axis=1)
    return np.clip(z / (np.std(z, axis=1, keepdims=True) + 1e-8), -3, 3)


def waveform_match(fm, web, candidate):
    """Check short waveforms across the full reference despite slow clock drift."""
    rate = 4000
    band = signal.butter(5, [150, 1200], fs=12000, btype="bandpass", output="sos")

    def prepare(audio):
        filtered = signal.sosfilt(band, audio)[::3]
        return np.tanh(filtered / max(np.std(filtered), 1e-10))

    x, y = prepare(fm), prepare(web)
    size = 2 * rate
    power = np.r_[0, np.cumsum(y * y)]
    energy = power[size:] - power[:-size]
    matches = []
    for starts in np.array_split(np.arange(0, len(x) - size + 1, size), 3):
        best = None
        for start in starts:
            part = x[start : start + size]
            dots = signal.correlate(y, part, mode="valid", method="fft")
            scores = np.abs(dots) / np.sqrt(np.maximum(energy * np.sum(part**2), 1e-10))
            peak = int(np.argmax(scores))
            value = float(scores[peak])
            delay = (peak - start) / rate
            scores[max(0, peak - rate // 4) : peak + rate // 4 + 1] = 0
            if value < 0.34 or value - scores.max() < 0.12 or abs(delay - candidate) > 0.04:
                continue
            if best is None or value > best[0]:
                best = value, delay
        if best:
            matches.append(best)
    if len(matches) < 2:
        raise ValueError("Ambiguous FM waveform")
    strength, delay = np.median(matches, axis=0)
    print(f"Waveform strength {strength:.3f}, sections {len(matches)}/3", flush=True)
    return float(delay), round(float(strength), 3), len(matches)


def match_audio(fm, web, narrow=False):
    a, b = features(fm), features(web)
    if a.shape[1] < 600 or b.shape[1] < a.shape[1]:
        raise ValueError("Insufficient audio")

    def match(x):
        dots = sum(
            signal.correlate(v, u, mode="valid", method="fft") for u, v in zip(x, b, strict=True)
        )
        power = np.r_[0, np.cumsum(np.sum(b * b, axis=0))]
        score = dots / np.sqrt(
            np.maximum(1e-8, np.sum(x * x) * (power[x.shape[1] :] - power[: -x.shape[1]]))
        )
        i = int(np.argmax(score))
        peak = float(score[i])
        score[max(0, i - 25) : i + 26] = -1
        return i, peak, peak - float(score.max())

    index, score, gap = match(a)
    n = a.shape[1] // 3
    agree = sum(abs(match(a[:, k : k + n])[0] - k - index) <= 5 for k in (0, n, 2 * n))
    print(f"Match strength {score:.3f}, margin {gap:.3f}, sections {agree}/3", flush=True)
    if narrow and agree >= 2 and (score < 0.34 or gap < 0.12):
        return waveform_match(fm, web, index / 100)
    if score < 0.34 or gap < 0.12 or agree < 2:
        raise ValueError("Ambiguous FM match")
    return index / 100, round(score, 3), agree
