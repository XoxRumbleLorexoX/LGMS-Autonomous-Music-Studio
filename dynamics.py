"""Offline, stereo-linked downward dynamic EQ. No live recording access."""

import os
import tempfile
from pathlib import Path

import numpy as np
from scipy import signal
from scipy.io import wavfile
from scipy.ndimage import maximum_filter1d

from bounce import digest
from engineering import db, pcm
from projects import media


def _energy(x, hop):
    power = np.max(np.square(x, dtype=np.float64), axis=1)
    starts = np.arange(0, len(x), hop)
    rms2 = np.add.reduceat(power, starts) / np.minimum(hop, len(x) - starts)
    return 10 * np.log10(np.maximum(rms2, 1e-16))


def _band(x, rate, lo, hi):
    sos = signal.butter(3, [lo, hi], btype="bandpass", fs=rate, output="sos")
    return _filtered(x, rate, sos)


def _filtered(x, rate, sos):
    out = np.empty_like(x, dtype=np.float32)
    # Filter padded blocks to bound scratch memory without shifting the timeline.
    for start in range(0, len(x), rate * 4):
        end = min(start + rate * 4, len(x))
        left = max(0, start - rate)
        right = min(len(x), end + rate)
        out[start:end] = signal.sosfiltfilt(sos, x[left:right], axis=0)[
            start - left : end - left
        ]
    return out


def _trial_delta(output, rate, hop, active, before, low, high):
    after = _energy(_band(output, rate, low, high), hop)

    def power(values):
        return np.mean(10 ** (values[active] / 10))

    return float(10 * np.log10(power(after) / power(before)))


def _apply_cut(output, component, rate, hop, desired, attack_ms, release_ms):
    attack, release = np.exp(-1000 * hop / rate / np.array([attack_ms, release_ms]))
    control = np.empty_like(desired)
    current = 0.0
    for i, value in enumerate(desired):
        coef = attack if value > current else release
        current = coef * current + (1 - coef) * value
        control[i] = current
    anchors = (np.arange(len(control)) + 0.5) * hop
    for start in range(0, len(output), rate * 4):
        end = min(len(output), start + rate * 4)
        gain = np.interp(np.arange(start, end), anchors, control)
        output[start:end] += component[start:end] * (
            10 ** (-gain[:, None] / 20) - 1
        )
    windows = np.flatnonzero(
        np.diff(np.r_[False, control > 0.5, False].astype(int))
    ).reshape(-1, 2)
    return control, windows


def _split_bands(x, rate, crossovers):
    # Adjacent low-pass differences telescope to the input, including DC
    # and the high residual. The dry signal stays in the output once.
    lower = None
    for hz in crossovers:
        sos = signal.butter(4, hz, btype="lowpass", fs=rate, output="sos")
        upper = _filtered(x, rate, sos)
        yield upper if lower is None else upper - lower
        lower = upper
    yield x - lower


def _multiband(x, rate, crossovers, bands):
    if not 1 <= len(crossovers) <= 4 or len(bands) != len(crossovers) + 1:
        raise ValueError("Need 1–4 crossovers and one more band than crossovers")
    last = 0
    for hz in crossovers:
        if type(hz) not in (float, int) or not last + 30 <= hz <= rate * 0.48:
            raise ValueError("Crossovers must ascend by at least 30 Hz, below Nyquist")
        last = hz
    ranges = {
        "threshold_db": (-80, 0), "ratio": (1, 20), "max_cut_db": (0, 12),
        "attack_ms": (1, 200), "release_ms": (10, 2000),
    }
    for band in bands:
        if not isinstance(band, dict) or band.keys() != ranges.keys():
            raise ValueError("Supply threshold_db, ratio, max_cut_db, attack_ms and release_ms")
        for key, (lo, hi) in ranges.items():
            if type(band[key]) not in (float, int) or not lo <= band[key] <= hi:
                raise ValueError(f"{key} must be between {lo} and {hi}")
    edges = [0, *crossovers, rate / 2]
    output = x.astype(np.float32, copy=True)
    hop = max(1, round(rate * 0.005))
    evidence = []
    for i, part in enumerate(_split_bands(x, rate, crossovers)):
        band = bands[i]
        excess = _energy(part, hop) - band["threshold_db"]
        desired = np.clip(excess * (1 - 1 / band["ratio"]), 0, band["max_cut_db"])
        control, windows = _apply_cut(
            output, part, rate, hop, desired, band["attack_ms"], band["release_ms"]
        )
        events = [(int(a) * hop, min(int(b) * hop, len(x))) for a, b in windows]
        evidence.append({
            **band, "low_hz": edges[i], "high_hz": edges[i + 1],
            "peak_cut_db": float(control.max()),
            "active_seconds": sum(b - a for a, b in events) / rate,
            "event_count": len(events),
            "first_events": [[a / rate, b / rate] for a, b in events[:30]],
        })
    if not np.isfinite(output).all():
        raise ValueError("Invalid render")
    return output, evidence


def process(
    x,
    rate,
    bands,
    attack_ms=8.0,
    release_ms=100.0,
    sibilance=False,
    *,
    level_aware=False,
):
    if not (
        1 <= len(bands) <= 5 and 1 <= attack_ms <= 200 and 10 <= release_ms <= 2000
    ):
        raise ValueError("Use 1–5 bands, 1–200 ms attack and 10–2000 ms release")
    hop = max(1, round(rate * 0.005))
    previous = 0
    output = x.astype(np.float32, copy=True)
    evidence = []
    for settings in bands:
        keys = {"low_hz", "high_hz", "threshold_db", "ratio", "max_cut_db"}
        if (
            not isinstance(settings, dict)
            or set(settings) != keys
            or any(
                type(v) not in (int, float) or not np.isfinite(v)
                for v in settings.values()
            )
        ):
            raise ValueError(
                "Provide finite numeric low_hz, high_hz, threshold_db, ratio and max_cut_db"
            )
        lo, hi, threshold, ratio, limit = (
            settings[k]
            for k in ("low_hz", "high_hz", "threshold_db", "ratio", "max_cut_db")
        )
        if not (
            previous <= lo
            and 30 <= lo
            and lo + 30 <= hi < rate / 2
            and -80 <= threshold <= 0
            and 1 <= ratio <= 20
            and 0 <= limit <= 12
        ):
            raise ValueError(
                "Use ascending non-overlapping bands below Nyquist and valid dynamics"
            )
        previous = hi
        component = _band(x, rate, lo, hi)
        levels = _energy(component, hop)
        calibration = {}
        if sibilance and level_aware:
            body = _energy(_band(x, rate, 150, 4000), hop)
            supported = (body > -60) & (body > levels + 6)
            seconds = float(supported.sum() * hop / rate)
            local_threshold = threshold
            if seconds >= 0.1:
                local_threshold = float(
                    np.clip(np.percentile(body[supported], 75) - 8, -48, threshold)
                )
                near = maximum_filter1d(
                    supported, size=2 * round(0.12 * rate / hop) + 1
                )
                # Strong consonants can obscure the calibration margin mid-burst.
                # Keep tracking while the underlying vocal body remains present.
                near |= body > local_threshold - 4
                threshold = np.where(near, local_threshold, threshold)
            calibration = {
                "near_body_threshold_db": local_threshold,
                "body_support_seconds": seconds,
            }
        desired = np.clip((levels - threshold) * (1 - 1 / ratio), 0, limit)
        if sibilance:
            # Gate action on high-band dominance as well as absolute level.
            middle = _energy(_band(x, rate, 1000, 4000), hop)
            desired = np.minimum(
                desired, np.clip((levels - middle + 4) * 0.5, 0, limit)
            )
        control, windows = _apply_cut(
            output, component, rate, hop, desired, attack_ms, release_ms
        )
        active = control > 0.5
        if calibration and active.any():
            calibration["trial_high_reduction_db"] = -_trial_delta(
                output, rate, hop, active, levels, lo, hi
            )
            calibration["trial_body_delta_db"] = (
                _trial_delta(output, rate, hop, active, body, 150, 4000)
                if body[active].max() > -60
                else None
            )
        evidence.append(
            {
                **settings,
                **calibration,
                "peak_cut_db": float(control.max()),
                "active_seconds": min(
                    len(x), int(np.count_nonzero(control > 0.5)) * hop
                )
                / rate,
                "event_count": len(windows),
                "longest_seconds": max(
                    (int(j - i) * hop / rate for i, j in windows), default=0.0
                ),
                "first_events": [
                    [int(i) * hop / rate, min(int(j) * hop, len(x)) / rate]
                    for i, j in windows[:30]
                ],
            }
        )
    if not np.isfinite(output).all():
        raise ValueError("Invalid render")
    return output, evidence


def deess(x, rate, *, level_aware=True):
    settings = {
        "low_hz": 5000,
        "high_hz": min(10500, rate * 0.46),
        "threshold_db": -30,
        "ratio": 2.5,
        "max_cut_db": 3.0,
    }
    y, details = process(x, rate, [settings], 4, 70, True, level_aware=level_aware)
    stats = details[0]
    # Sustained upper-band energy may be intentional or a misidentified stem.
    reason = None
    if stats["active_seconds"] > 0.35 * len(x) / rate or stats["longest_seconds"] > 0.8:
        reason = "sustained high-band activity"
    elif level_aware and stats["peak_cut_db"] > 0:
        if stats.get("trial_high_reduction_db", 0) < 0.2:
            reason = "insufficient measured high-band reduction"
        elif abs(stats.get("trial_body_delta_db") or 0) > 0.5:
            reason = "excessive vocal body change"
    if reason:
        return x, {
            **stats,
            "applied": False,
            "bypass_reason": reason,
            "applied_peak_cut_db": 0.0,
        }
    return y, {
        **stats,
        "applied": stats["peak_cut_db"] > 0,
        "applied_peak_cut_db": stats["peak_cut_db"],
    }


def dynamic_eq(
    source: str,
    destination: str,
    bands: list[dict],
    attack_ms: float = 8,
    release_ms: float = 100,
) -> dict:
    """Apply 1–5 separate downward compression bands to integer PCM WAV. Each needs low_hz, high_hz,
    threshold_db (-80..0 dBFS), ratio (1..20), max_cut_db (0..12). No makeup gain.
    """
    return _render(source, destination, process, bands, attack_ms, release_ms)


def multiband_compress(
    source: str, destination: str, crossovers_hz: list[float], bands: list[dict]
) -> dict:
    """Compress a local PCM WAV in 2–5 stereo-linked bands with no makeup gain.
    Give 1–4 ascending crossovers in Hz (30 Hz spacing, max 48% of sample rate).
    Each band, low to high, needs threshold_db (-80..0), ratio (1..20),
    max_cut_db (0..12), attack_ms (1..200), release_ms (10..2000).
    Returns reduction events above 0.5 dB and any separate safety trim.
    """
    return _render(source, destination, _multiband, crossovers_hz, bands)


def _render(source, destination, processor, *args):
    src, dst = media(source), media(destination)
    if src.suffix.lower() != ".wav" or dst.suffix.lower() != ".wav" or dst.exists():
        raise ValueError("Choose a WAV and an unused WAV output")
    original = digest(src)
    rate, x = pcm(src)
    if len(x) < rate or x.size > 32_000_000:
        raise ValueError("Use 1 s or more and at most 32 million channel samples")
    y, evidence = processor(x, rate, *args)
    trim = min(1.0, 0.98 / max(1e-10, float(np.max(abs(y)))))
    with tempfile.TemporaryDirectory(dir=dst.parent) as tmp:
        temp = Path(tmp) / "eq.wav"
        wavfile.write(temp, rate, np.rint(y * (trim * 2147483647)).astype(np.int32))
        check_rate, check = pcm(temp)
        if (
            check_rate != rate
            or check.shape != x.shape
            or np.max(abs(check)) > 0.981
            or digest(src) != original
        ):
            raise ValueError("Failed output or input verification")
        checksum = digest(temp)
        os.link(temp, dst)
    return {
        "output": str(dst),
        "sha256": checksum,
        "bands": evidence,
        "safety_trim_db": db(trim),
        "frames": len(x),
    }
