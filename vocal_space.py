"""Local vocal-keyed, stereo-linked attenuation of overlapping presence bands."""

import numpy as np
from scipy.fft import irfft, rfft, rfftfreq
from scipy.signal.windows import hann

EDGES = (1000, 1500, 2200, 3200, 4500)
LIMIT = 2.5


def _weights(freq):
    # Crossfade adjacent controls over 100 Hz. Total weight never exceeds one.
    ramps = np.clip((freq[None, :] - np.array(EDGES)[:, None] + 50) / 100, 0, 1)
    return ramps[:-1] - ramps[1:]


def _levels(spectrum, bins, scale):
    power = np.mean(np.abs(spectrum) ** 2, axis=1)
    return 10 * np.log10(np.maximum(np.add.reduceat(power, bins)[:-1] * scale, 1e-16))


def _block(x, start, n):
    if start >= 0 and start + n <= len(x):
        return x[start : start + n]
    result = np.zeros((n, x.shape[1]), dtype=x.dtype)
    left = max(start, 0)
    right = min(start + n, len(x))
    result[left - start : right - start] = x[left:right]
    return result


def make_space(backing, lead, rate):
    """Apply only the spectral difference to the bed. Preserve sample count and stereo timing."""
    if (
        rate < 16000
        or len(lead) != len(backing)
        or len(lead) < rate
        or any(
            x.ndim != 2 or x.shape[1] not in (1, 2) or not np.isfinite(x).all()
            for x in (backing, lead)
        )
    ):
        raise ValueError(
            "Supply aligned finite mono or stereo stems at 16 kHz or higher"
        )
    hop = round(rate / 100)
    size = 4 * hop
    window = hann(size, sym=False)[:, None]
    scale = 2 / (size * np.sum(window**2))
    freq = rfftfreq(size, 1 / rate)
    bins = np.searchsorted(freq, EDGES)
    weights = _weights(freq)
    # Periodic Hann squared sums to 1.5 at four overlapping frames.
    output = backing.astype(np.float32, copy=True)
    state = np.zeros(4)
    controls = []
    gaps = []
    attack, release = np.exp(-hop / rate / np.array([0.025, 0.120]))
    for start in range(-3 * hop, len(backing), hop):
        bed = rfft(_block(backing, start, size) * window, axis=0)
        vocal = rfft(_block(lead, start, size) * window, axis=0)
        b, v = _levels(bed, bins, scale), _levels(vocal, bins, scale)
        delta = b - v
        # Avoid chasing low-level leakage far below the strongest vocal band.
        competing = (v > -52) & (v >= v.max() - 12) & (delta >= 3)
        # Padded edges can create artificial high-frequency energy. Let existing
        # reduction decay there and do not trigger a new cut on a partial frame.
        if start < 0 or start + size > len(backing):
            competing.fill(False)
        desired = np.where(competing, np.minimum(LIMIT, delta * 0.4), 0.0)
        state = desired + (state - desired) * np.where(desired > state, attack, release)
        center = start + 2 * hop
        if 0 <= center < len(backing):
            controls.append(state.copy())
            if competing.any():
                gaps.append(float(delta[competing].max()))
        if state.max() < 1e-5:
            continue
        reduction = state @ weights
        difference = (
            irfft(bed * np.expm1(-np.log(10) / 20 * reduction[:, None]), n=size, axis=0)
            * window
            / 1.5
        )
        left, right = max(0, start), min(len(backing), start + size)
        output[left:right] += difference[left - start : right - start]
    controls = np.array(controls)
    bands = []
    for i, control in enumerate(controls.T):
        spans = np.flatnonzero(
            np.diff(np.r_[False, control >= 0.5, False].astype(int))
        ).reshape(-1, 2)
        bands.append(
            {
                "band_hz": list(EDGES[i : i + 2]),
                "peak_cut_db": round(float(control.max()), 4),
                "event_count": len(spans),
                "first_events": [
                    [
                        round(int(s) * hop / rate, 6),
                        round(min(len(lead), int(e) * hop) / rate, 6),
                    ]
                    for s, e in spans[:20]
                ],
            }
        )
    return output, {
        "processor": "selective",
        "bands": bands,
        "active_seconds": min(len(lead), len(gaps) * hop) / rate,
        "median_backing_minus_vocal_db": float(np.median(gaps)) if gaps else None,
        "maximum_backing_reduction_db": float(controls.max()),
        "measure": "Strongest competing presence band per active frame. Verify intelligibility by ear.",
    }


def verify_controls(evidence):
    """Reject inconsistent control logs when retrieving a queued result."""
    bands = evidence["bands"]
    maximum = evidence["maximum_backing_reduction_db"]
    if (
        len(bands) != 4
        or not 0 <= maximum <= LIMIT
        or abs(max(b["peak_cut_db"] for b in bands) - maximum) > 0.000051
    ):
        raise ValueError("Inconsistent backing reduction")
    for i, band in enumerate(bands):
        spans = band["first_events"]
        if (
            band["band_hz"] != list(EDGES[i : i + 2])
            or not 0 <= band["peak_cut_db"] <= LIMIT
            or len(spans) != min(20, band["event_count"])
            or spans
            and band["peak_cut_db"] < 0.5
        ):
            raise ValueError("Invalid vocal band")
        previous = 0
        for start, end in spans:
            if not previous <= start < end or not np.isfinite(end):
                raise ValueError("Invalid backing intervals")
            previous = end
