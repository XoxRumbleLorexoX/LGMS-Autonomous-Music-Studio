"""Offline linked-channel peak control for modest overshoots in 24-bit premaster WAVs."""

import math
import wave

import numpy as np
from scipy.ndimage import maximum_filter1d, uniform_filter1d

from critic import _samples

LIMIT_DB = 3.0
RELEASE_DB_S = 40.0
CEILING_DBFS = -1.25


def envelope(x, rate, gain):
    """Reserve a four-ms plateau around peaks and smooth it without delaying the audio."""
    peak = np.max(np.abs(x), axis=1)
    needed = np.maximum(0, 20 * np.log10(np.maximum(peak, 1e-15)) + gain - CEILING_DBFS)
    if np.max(needed) > LIMIT_DB + 1e-6:
        raise ValueError("Peak correction exceeds safe range")
    radius = max(2, round(rate * 0.004))
    held = maximum_filter1d(needed, 2 * radius + 1, mode="nearest")
    ramp = np.arange(len(held)) * RELEASE_DB_S / rate
    released = np.maximum.accumulate(held + ramp) - ramp
    smooth = uniform_filter1d(released, 2 * radius + 1, mode="nearest")
    return np.maximum(needed, smooth)


def limit_peaks(source, destination, gain):
    """Use identical gain for both channels. The final true peak is independently metered."""
    if not math.isfinite(gain):
        raise ValueError("Invalid gain")
    maximum = 0.0
    active = 0
    with (
        wave.open(str(source), "rb") as src,
        destination.open("xb") as stream,
        wave.open(stream, "wb") as dst,
    ):
        channels, width, rate, frames = src.getparams()[:4]
        if channels not in (1, 2) or width != 3 or not frames:
            raise ValueError("Expected mono/stereo 24-bit WAV")
        dst.setparams(src.getparams())
        # Include the entire possible release history plus both smoothing margins.
        pad = math.ceil(rate * (LIMIT_DB / RELEASE_DB_S + 0.012))
        for start in range(0, frames, rate):
            left = max(0, start - pad)
            end = min(frames, start + rate)
            src.setpos(left)
            samples = _samples(src, min(frames, end + pad) - left)
            if len(samples) != min(frames, end + pad) - left:
                raise ValueError("Truncated peak-control input")
            keep = slice(start - left, end - left)
            cut = envelope(samples, rate, gain)[keep]
            maximum = max(maximum, float(cut.max()))
            active += int(np.count_nonzero(cut > 0.1))
            out = samples[keep] * np.power(10, (gain - cut[:, None]) / 20)
            quantised = np.rint(out * 8388608).astype("<i4")
            if np.max(abs(quantised)) >= 8388608:
                raise ValueError("Unsafe limiter output")
            dst.writeframesraw(quantised.view(np.uint8).reshape(-1, 4)[:, :3].tobytes())
    return {
        "maximum_reduction_db": round(maximum, 4),
        "affected_fraction": round(active / frames, 6),
        "sample_ceiling_dbfs": CEILING_DBFS,
    }
