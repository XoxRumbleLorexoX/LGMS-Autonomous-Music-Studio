"""Offline, stereo-linked downward dynamic EQ. No live recording access."""

import os
import tempfile
from pathlib import Path

import numpy as np
from scipy import signal
from scipy.io import wavfile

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


def process(x, rate, bands, attack_ms=8.0, release_ms=100.0, sibilance=False):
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
        desired = np.clip((levels - threshold) * (1 - 1 / ratio), 0, limit)
        if sibilance:
            # Gate action on high-band dominance as well as absolute level.
            middle = _energy(_band(x, rate, 1000, 4000), hop)
            desired = np.minimum(
                desired, np.clip((levels - middle + 4) * 0.5, 0, limit)
            )
        attack, release = np.exp(-1000 * hop / rate / np.array([attack_ms, release_ms]))
        control = np.empty_like(desired)
        current = 0.0
        for i, value in enumerate(desired):
            coef = attack if value > current else release
            current = coef * current + (1 - coef) * value
            control[i] = current
        anchors = (np.arange(len(control)) + 0.5) * hop
        for start in range(0, len(x), rate * 4):
            end = min(len(x), start + rate * 4)
            gain = np.interp(np.arange(start, end), anchors, control)
            output[start:end] += component[start:end] * (
                10 ** (-gain[:, None] / 20) - 1
            )
        windows = np.flatnonzero(
            np.diff(np.r_[False, control > 0.5, False].astype(int))
        ).reshape(-1, 2)
        evidence.append(
            {
                **settings,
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


def deess(x, rate):
    settings = {
        "low_hz": 5000,
        "high_hz": min(10500, rate * 0.46),
        "threshold_db": -30,
        "ratio": 2.5,
        "max_cut_db": 3.0,
    }
    y, details = process(x, rate, [settings], 4, 70, True)
    stats = details[0]
    # Sustained upper-band energy may be intentional or a misidentified stem.
    if stats["active_seconds"] > 0.35 * len(x) / rate or stats["longest_seconds"] > 0.8:
        return x, {
            **stats,
            "applied": False,
            "bypass_reason": "sustained high-band activity",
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
    src, dst = media(source), media(destination)
    if src.suffix.lower() != ".wav" or dst.suffix.lower() != ".wav" or dst.exists():
        raise ValueError("Choose a WAV and an unused WAV output")
    original = digest(src)
    rate, x = pcm(src)
    if len(x) < rate or x.size > 32_000_000:
        raise ValueError("Use 1 s or more and at most 32 million channel samples")
    y, evidence = process(x, rate, bands, attack_ms, release_ms)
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
