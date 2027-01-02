"""Optional linear clock correction for simultaneous captures of the same source."""

import json
import math
import shutil
import tempfile
import wave
from pathlib import Path

import numpy as np
from scipy import signal
from scipy.io import wavfile

from alignment import _info
from bounce import digest
from engineering import loudness
from input_copies import snapshot_inputs, verify_inputs
from pitch_preview import integer_audio
from projects import media
from review import matched_previews

LIMIT = 150e-6


def _lag(a, b, radius):
    """Normalised cross-correlation with a wider search interval in b."""
    x = a.astype(float)
    x -= x.mean()
    y = b.astype(float)
    n = len(x)
    energy = float(x @ x)
    if energy < 1e-10 * n * 2**62:
        return None

    def rolling(z):
        sums = np.r_[0.0, np.cumsum(z)]
        return sums[n:] - sums[:-n]

    variance = rolling(y * y) - rolling(y) ** 2 / n
    cc = signal.correlate(y, x, mode="valid", method="fft") / np.sqrt(
        energy * np.maximum(variance, 1.0)
    )
    index = int(np.argmax(abs(cc)))
    if index in (0, len(cc) - 1) or abs(cc[index]) < 0.68:
        return None
    if abs(cc[index]) - np.max(abs(cc)[abs(np.arange(len(cc)) - index) > 2]) < 0.12:
        return None
    left, peak, right = cc[index - 1 : index + 2]
    fraction = (
        0.5 * (left - right) / (left - 2 * peak + right)
        if left - 2 * peak + right
        else 0.0
    )
    return round(float(index - radius + fraction), 5), round(float(peak), 5)


def _windows(pair, centres, half, radius, shift=0):
    rows = []
    for pos in centres:
        mid = int(pos) + shift
        start = mid - half
        for ch in range(pair[0].shape[1]):
            result = _lag(
                pair[0][start : mid + half, ch],
                pair[1][start - radius : mid + half + radius, ch],
                radius,
            )
            if result:
                rows.append(
                    {
                        "frame": int(pos),
                        "channel": ch + 1,
                        "lag_samples": result[0],
                        "correlation": result[1],
                    }
                )
    return rows


def _supported(rows, centres, channels):
    if any(r["correlation"] <= 0 for r in rows):
        return False
    for ch in range(1, channels + 1):
        hits = [r["frame"] for r in rows if r["channel"] == ch]
        if (
            len(hits) < 0.8 * len(centres)
            or hits[0] > centres[1]
            or hits[-1] < centres[-2]
        ):
            return False
    return True


def _fit(rows, centres, channels, rate, frames):
    if not _supported(rows, centres, channels):
        return None
    times = np.array([r["frame"] for r in rows])
    lags = np.array([r["lag_samples"] for r in rows])
    slope, offset = np.polyfit(times, lags, 1)
    residual = max(abs(lags - (times * slope + offset)))
    if (
        abs(offset) > rate * 0.02
        or abs(slope) > LIMIT
        or abs(slope * frames) < 4
        or residual > 0.7
    ):
        return None
    return float(offset), float(slope)


def _resample(x, offset, slope):
    # One common time map for both channels. Keep the complete source timeline
    # plus the windowed sinc filter tails, without wrapping the waveform.
    ratio = 1 + slope
    pad = 24
    delay = max(0, math.ceil((offset + pad) / ratio))
    count = math.ceil((len(x) + pad - offset) / ratio) + delay
    out = np.zeros((count, x.shape[1]), np.int32)
    taps = np.arange(-pad + 1, pad + 1)
    frac = np.arange(2049)[:, None] / 2048
    d = taps - frac
    table = np.sinc(d) * np.sinc(d / pad)
    table /= table.sum(axis=1, keepdims=True)
    for start in range(0, count, 8192):
        pos = (np.arange(start, min(start + 8192, count)) - delay) * ratio + offset
        floor = np.floor(pos).astype(int)
        idx = floor[:, None] + taps
        kernel = table[np.rint((pos - floor) * 2048).astype(int)]
        kernel[(idx < 0) | (idx >= len(x))] = 0
        block = np.rint(np.einsum("ij,ijk->ik", kernel, x[np.clip(idx, 0, len(x) - 1)]))
        if np.max(abs(block)) >= 2**31:
            return None, delay
        out[start : start + len(pos)] = block.astype(np.int32)
    return out, delay


def _blend(path, first, second, padding, rate):
    # Both listening versions use the same timeline and equal weights.
    with wave.open(str(path), "wb") as stream:
        stream.setparams((first.shape[1], 4, rate, len(first), "NONE", "PCM"))
        for start in range(0, len(first), rate):
            block = first[start : start + rate].astype(np.int64)
            a = max(padding, start)
            b = min(len(second) + padding, start + len(block))
            if a < b:
                block[a - start : b - start] += second[a - padding : b - padding]
            stream.writeframesraw(np.rint(block / 2).astype("<i4").tobytes())


def _listening(stage, first, original, corrected, delay, rate):
    if len(first) > 1200 * rate:
        return {
            "status": "skipped",
            "reason": "Pair exceeds the listening preview duration limit",
        }
    a, b = stage / "Before.wav", stage / "After.wav"
    _blend(a, first, original, delay, rate)
    _blend(b, first, corrected, 0, rate)
    try:
        meters = [loudness(str(p)) for p in (a, b)]
        pair = matched_previews(stage, a, b, meters, lambda stage: None)
    except ValueError as exc:
        if str(exc) not in (
            "Unverified preview levels",
            "Preview loudness mismatch",
            "No measurable programme loudness",
        ):
            raise
        return {"status": "skipped", "reason": str(exc)}
    return {"status": "matched", "levels": meters, "previews": pair}


def _render(root, pair, rate, report):
    n = min(map(len, pair))
    channels = pair[0].shape[1]
    half = min(round(0.025 * rate), 2048)
    radius = math.ceil(0.022 * rate + n * LIMIT)
    centres = np.linspace(radius + half, n - radius - half, 31, dtype=int)
    training = centres[::2]
    validation = centres[1::2]
    rows = _windows(pair, training, half, radius)
    report["fit_windows"] = rows
    fit = _fit(rows, training, channels, rate, n)
    if fit is None:
        return "No consistent positive-polarity linear drift within limits"
    offset, slope = fit
    report.update(
        second_initial_delay_samples=round(offset, 5), drift_ppm=round(slope * 1e6, 5)
    )
    held = _windows(pair, validation, half, radius)
    report["validation_before"] = held
    if not _supported(held, validation, channels) or any(
        abs(r["lag_samples"] - offset - slope * r["frame"]) > 0.75 for r in held
    ):
        return "Independent windows do not support the fitted drift"
    second, delay = _resample(pair[1], offset, slope)
    if second is None:
        return "Insufficient sample headroom for resampling"
    size = max(len(pair[0]) + delay, len(pair[1]) + delay, len(second))
    first = np.pad(pair[0], ((delay, size - delay - len(pair[0])), (0, 0)))
    if len(second) < size:
        second = np.pad(second, ((0, size - len(second)), (0, 0)))
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        files = []
        decoded = []
        for name, data in (("First.wav", first), ("Second.wav", second)):
            path = Path(tmp) / name
            wavfile.write(path, rate, data)
            sr, y = wavfile.read(path, mmap=True)
            if (
                sr != rate
                or y.dtype != np.int32
                or not np.array_equal(y.reshape(data.shape), data)
            ):
                raise ValueError("Drift render changed")
            files.append(path)
            decoded.append(y.reshape(data.shape))
        after = _windows(decoded, validation, half, radius, delay)
        report["validation_after"] = after
        if (
            not _supported(after, validation, channels)
            or {(r["frame"], r["channel"]) for r in held}
            - {(r["frame"], r["channel"]) for r in after}
            or any(abs(r["lag_samples"]) > 0.75 for r in after)
        ):
            return "Residual lag could not be verified"
        try:
            meters = [
                loudness(str(p)) for p in (root / "Inputs/reference.wav", files[1])
            ]
        except ValueError as exc:
            if str(exc) != "No measurable programme loudness":
                raise
            return str(exc)
        report["second_levels"] = meters
        if meters[1]["dbtp"] > -1 or abs(meters[0]["lufs"] - meters[1]["lufs"]) > 0.5:
            return "Corrected take failed peak or integrated level check"
        listening = _listening(Path(tmp), first, pair[1], second, delay, rate)
        report["listening"] = listening
        if listening["status"] == "matched":
            for label in "AB":
                preview = Path(tmp) / (label + ".wav")
                if digest(preview) != listening["previews"][label]["sha256"]:
                    raise ValueError("Drift listening preview changed")
                files.append(preview)
        hashes = {p.name: digest(p) for p in files}
        for path in files:
            path.rename(root / path.name)
        report.update(
            frames=size,
            first_padding_samples=delay,
            outputs=hashes,
            maximum_residual_samples=max(abs(r["lag_samples"]) for r in after),
        )
    return None


def drift_preview(first: str, second: str) -> dict:
    """Audition clock drift correction for two simultaneous captures of the SAME signal only. Creates copies, never modifies a project or overwrites the inputs."""
    paths = {"source": media(first), "reference": media(second)}
    a, b = paths.values()
    rate, n, channels = _info(a)
    sr, m, c = _info(b)
    if (
        sr != rate
        or c != channels
        or a.samefile(b)
        or min(n, m) < rate * 5
        or abs(n - m) > rate * 0.022 + min(n, m) * LIMIT
    ):
        raise ValueError(
            "Choose distinct simultaneous WAVs of at least five seconds with matching rates, channels and nearly equal duration"
        )
    if shutil.disk_usage(a.parent).free < (n + m) * channels * 24:
        raise ValueError("Insufficient space for drift preview")
    hashes = {k: digest(v) for k, v in paths.items()}
    root = Path(tempfile.mkdtemp(prefix="LGMS-Drift-", dir=a.parent))
    copies = snapshot_inputs(root, paths, hashes)
    pair = [integer_audio(p) for p in copies.values()]
    report = {
        "folder": str(root),
        "input_backups": hashes,
        "rate": rate,
        "outputs": {},
        "listening_required": True,
        "release_approved": False,
    }
    reason = _render(root, pair, rate, report)
    report["status"] = "unchanged" if reason else "alternative"
    if reason:
        report["reason"] = reason
    verify_inputs(root / "Inputs", hashes)
    if any(digest(p) != hashes[k] for k, p in paths.items()) or any(
        digest(root / k) != sha for k, sha in report["outputs"].items()
    ):
        raise ValueError("Capture or preview changed")
    with (root / "Drift.json").open("x") as f:
        json.dump(report, f, indent=2, allow_nan=False)
    return report
