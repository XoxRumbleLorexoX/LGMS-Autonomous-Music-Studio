"""Read-only monophonic pitch and voiced-entry observations on local PCM."""

import itertools
import wave

import numpy as np
from scipy import signal
from scipy.fft import irfft, rfft

from bounce import digest
from engineering import pcm
from projects import media

RATE = 8000
WINDOW = 640
HOP = 160
STEP = HOP / RATE
LIMIT = 40


def _track(audio, rate):
    # Use the stronger channel to avoid cancelling an inverted stereo copy.
    channel = int(np.argmax(np.mean(audio**2, axis=0)))
    y = signal.resample_poly(audio[:, channel], RATE, rate)
    frames = np.lib.stride_tricks.sliding_window_view(y, WINDOW)[::HOP]
    cents = np.full(len(frames), np.nan)
    scores = np.zeros(len(frames))
    lags = np.arange(1, 136)
    for start in range(0, len(frames), 256):
        x = frames[start : start + 256].astype(float)
        x -= x.mean(axis=1, keepdims=True)
        # Normalise by the energy actually shared at each lag.
        power = np.cumsum(x * x, axis=1)
        valid = power[:, -1] / WINDOW > 10 ** (-55 / 10)
        if not valid.any():
            continue
        spec = rfft(x, 1024, axis=1)
        ac = irfft(abs(spec) ** 2, 1024, axis=1)[:, lags]
        total = power[:, WINDOW - lags - 1] + power[:, [-1]] - power[:, lags - 1]
        corr = 2 * ac / np.maximum(total, 1e-16)
        peaks = (
            (corr[:, 1:-1] > corr[:, :-2])
            & (corr[:, 1:-1] >= corr[:, 2:])
            & (corr[:, 1:-1] >= 0.9)
        )
        rows = np.flatnonzero(valid & peaks.any(axis=1))
        if not len(rows):
            continue
        idx = 1 + np.argmax(peaks[rows], axis=1)
        a, b, c = corr[rows, idx - 1], corr[rows, idx], corr[rows, idx + 1]
        offset = 0.5 * (a - c) / (a - 2 * b + c)
        hz = RATE / (lags[idx] + offset)
        good = (hz >= 65) & (hz <= 900)
        pos = start + rows[good]
        cents[pos] = 1200 * np.log2(hz[good] / 440)
        scores[pos] = np.clip(b[good], 0, 1)
    return cents, scores, channel + 1


def _runs(mask):
    return np.flatnonzero(np.diff(np.r_[False, mask, False].astype(int))).reshape(-1, 2)


def _time(frame):
    return round(float(frame * STEP + WINDOW / (2 * RATE)), 3)


def _entries(track):
    # Report starts of sustained periodic sound, never infer word or beat onsets.
    spans = []
    for a, b in _runs(np.isfinite(track)):
        if b - a < 5:
            continue
        if spans and a - spans[-1][1] < 8:
            spans[-1][1] = b
        else:
            spans.append([a, b])
    return np.array([a for a, b in spans if b - a >= 10], dtype=int)


def _compare_entries(track, guide):
    take, ref = _entries(track), _entries(guide)
    pairs = 0
    events = []
    for a in take:
        if a == 0:
            continue
        options = ref[np.abs(ref - a) <= 12]
        if (
            len(options) != 1
            or options[0] == 0
            or np.count_nonzero(abs(take - options[0]) <= 12) != 1
        ):
            continue
        b = options[0]
        pairs += 1
        if abs(a - b) >= 3:
            events.append(
                {
                    "lead_s": _time(a),
                    "guide_s": _time(b),
                    "offset_ms": int((a - b) * 20),
                }
            )
    return {
        "lead_entries": len(take),
        "guide_entries": len(ref),
        "paired": pairs,
        "flagged": len(events),
        "events": events[:LIMIT],
    }


def _holds(track, score, guide, tuning):
    mask = np.isfinite(track)
    if guide is not None:
        mask &= np.isfinite(guide)
    # Stable centres only. Avoid splitting slides into short, apparently flat notes.
    holds = 0
    events = []
    for a, b in _runs(mask):
        if b - a < 18:
            continue
        jump = abs(np.diff(track[a:b])) > 55
        if guide is not None:
            jump |= abs(np.diff(guide[a:b])) > 55
        edges = np.r_[a, a + 1 + np.flatnonzero(jump), b]
        for left, right in itertools.pairwise(edges):
            if right - left < 18:
                continue
            section = track[left:right]
            if np.ptp(np.percentile(section, [10, 90])) > 30:
                continue
            center = np.median(section)
            if guide is not None:
                other = guide[left:right]
                if np.ptp(np.percentile(other, [10, 90])) > 30:
                    continue
                delta = float(center - np.median(other))
            else:
                relative = center - 1200 * np.log2(tuning / 440)
                delta = float(relative - 100 * np.rint(relative / 100))
            holds += 1
            if abs(delta) < 25:
                continue
            events.append(
                {
                    "start_s": _time(left),
                    "end_s": _time(right - 1),
                    "offset_cents": round(delta, 1),
                    "periodicity": round(float(np.median(score[left:right])), 3),
                    "check": "different pitch or register"
                    if abs(delta) >= 100
                    else "sustained offset",
                }
            )
    return {"stable_spans": holds, "flagged": len(events), "events": events[:LIMIT]}


def analyse_lead(audio, rate, guide=None, tuning=440.0):
    if not 400 <= tuning <= 480:
        raise ValueError("Choose a tuning between 400 and 480 Hz")
    if guide is not None and len(guide) != len(audio):
        raise ValueError("Use an aligned guide with the same duration")
    track, score, channel = _track(audio, rate)
    reference = None
    result = {
        "basis": "guide" if guide is not None else "equal temperament",
        "channel": channel,
        "frame_step_ms": 20,
        "window_ms": 80,
        "voiced_fraction": round(float(np.mean(np.isfinite(track))), 4),
        "listening_required": True,
    }
    if guide is not None:
        reference, _, result["guide_channel"] = _track(guide, rate)
        result["entries"] = _compare_entries(track, reference)
    else:
        result["a4_hz"] = float(tuning)
    result["pitch"] = _holds(track, score, reference, tuning)
    return result


def vocal_review(source: str, guide: str = "", a4_hz: float = 440.0) -> dict:
    """Inspect an isolated single-voice PCM WAV. Optional aligned guide WAV compares held pitches and voiced entries. Positive values mean higher or later. Without a guide, use A4 tuning only. No edits or listening verdict."""
    files = [media(source)]
    if guide:
        files.append(media(guide))
        if files[0].samefile(files[1]) or a4_hz != 440:
            raise ValueError("Choose a distinct guide and omit A4 tuning")
    geometry = []
    for path in files:
        if path.suffix.lower() != ".wav" or not path.is_file():
            raise ValueError("Use a local PCM WAV")
        with wave.open(str(path)) as f:
            rate, n = f.getframerate(), f.getnframes()
            if (
                not 16000 <= rate <= 192000
                or n < rate
                or n * f.getnchannels() > 32_000_000
            ):
                raise ValueError(
                    "Use at least one second at 16–192 kHz, up to 32 million channel samples"
                )
            geometry.append((rate, n))
    if len(set(geometry)) > 1:
        raise ValueError("Align guide sample rate and frame count")
    hashes = [digest(p) for p in files]
    audio = [pcm(p)[1] for p in files]
    result = analyse_lead(audio[0], rate, audio[1] if guide else None, a4_hz)
    if hashes != [digest(p) for p in files]:
        raise ValueError("A vocal input changed during review")
    return {**result, "input_sha256": hashes}
