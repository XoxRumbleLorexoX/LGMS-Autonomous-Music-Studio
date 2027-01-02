"""Estimate a stable, short delay between two captures of one performance."""

import json
import tempfile
import wave
from pathlib import Path

import numpy as np
from scipy import signal
from scipy.io import wavfile

from bounce import digest
from input_copies import snapshot_inputs, verify_inputs
from projects import media


def _info(path):
    if path.suffix.lower() != ".wav" or not path.is_file():
        raise ValueError("Choose two PCM WAV files")
    with wave.open(str(path)) as stream:
        rate, frames = stream.getframerate(), stream.getnframes()
        channels = stream.getnchannels()
        if (
            stream.getsampwidth() not in (2, 3, 4)
            or channels not in (1, 2)
            or not 16000 <= rate <= 192000
            or frames < rate
            or frames * channels > 32000000
        ):
            raise ValueError(
                "Expected mono/stereo 16–32 bit PCM, 1 s or more, up to 32M samples"
            )
        return rate, frames, channels


def _measure(first, second, rate):
    # Positive lag means that the second capture arrives later.
    radius = round(rate * 0.02)
    width = rate // 4
    starts = np.linspace(0, len(first) - width, min(12, len(first) // width), dtype=int)
    observations = []
    for start in starts:
        for channel in range(first.shape[1]):
            a, b = [
                x[start : start + width, channel].astype(float) for x in (first, second)
            ]
            a -= a.mean()
            b -= b.mean()
            scale = np.linalg.norm(a) * np.linalg.norm(b)
            if scale == 0:
                continue
            center = width - 1
            values = (
                signal.correlate(b, a, method="fft")[
                    center - radius : center + radius + 1
                ]
                / scale
            )
            peak = int(np.argmax(abs(values)))
            lag = peak - radius
            runner = np.max(abs(values)[abs(np.arange(len(values)) - peak) > 2])
            strength = abs(values[peak])
            observations.append(
                {
                    "start_s": round(int(start) / rate, 5),
                    "channel": channel + 1,
                    "lag_samples": lag,
                    "polarity": 1 if values[peak] > 0 else -1,
                    "correlation": round(float(values[peak]), 5),
                    "distinct": bool(
                        strength >= 0.7
                        and strength - runner >= 0.12
                        and abs(lag) < radius
                    ),
                }
            )
    strong = [x for x in observations if x["distinct"]]
    if (
        len({x["start_s"] for x in strong}) < 3
        or len(strong) < 0.8 * len(observations)
        or len({(x["lag_samples"], x["polarity"]) for x in strong}) != 1
        or len({x["channel"] for x in strong}) != first.shape[1]
    ):
        return None, observations
    return (strong[0]["lag_samples"], strong[0]["polarity"]), observations


def align_captures(first: str, second: str) -> dict:
    """Create an optional time-aligned WAV pair for two simultaneous captures of the SAME performance only. Preserve tails and originals. Skip ambiguous delays and polarity inversions."""
    sources = {"source": media(first), "reference": media(second)}
    a, b = sources.values()
    rate, frames, channels = _info(a)
    if (rate, frames, channels) != _info(b) or a.samefile(b):
        raise ValueError("Use distinct WAVs with equal rates, channels and lengths")
    hashes = {k: digest(v) for k, v in sources.items()}
    root = Path(tempfile.mkdtemp(prefix="LGMS-Alignment-", dir=a.parent))
    copies = snapshot_inputs(root, sources, hashes)
    pair = []
    for path in copies.values():
        actual, samples = wavfile.read(path)
        if actual != rate or len(samples) != frames:
            raise ValueError("Capture length or rate changed")
        pair.append(samples.reshape(frames, channels))
    del samples
    decision, evidence = _measure(*pair, rate)
    report = {
        "folder": str(root),
        "rate": rate,
        "input_backups": hashes,
        "windows": evidence,
        "outputs": {},
        "listening_required": True,
        "status": "ambiguous",
    }
    if decision:
        lag, polarity = decision
        report.update(second_delay_samples=lag, second_delay_ms=1000 * lag / rate)
        if polarity < 0:
            report["status"] = "check polarity"
        elif lag == 0:
            report["status"] = "already aligned"
        else:
            # Delay the earlier capture, extend both timelines and never discard a sample.
            for name, x, delay in zip(
                ("First.wav", "Second.wav"),
                pair,
                (max(lag, 0), max(-lag, 0)),
                strict=True,
            ):
                target = root / name
                padded = np.pad(x, ((delay, abs(lag) - delay), (0, 0)))
                with target.open("xb") as stream:
                    wavfile.write(stream, rate, padded)
                actual, decoded = wavfile.read(target)
                if actual != rate or not np.array_equal(
                    decoded.reshape(padded.shape), padded
                ):
                    raise ValueError("Alignment export mismatch")
                report["outputs"][name] = {
                    "sha256": digest(target),
                    "delay_samples": delay,
                }
                del padded, decoded
            del x, pair
            aligned = [
                wavfile.read(root / name)[1].reshape(-1, channels)
                for name in report["outputs"]
            ]
            after, _ = _measure(*aligned, rate)
            if any(
                digest(root / name) != item["sha256"]
                for name, item in report["outputs"].items()
            ):
                raise ValueError("Alignment output changed")
            if after != (0, 1):
                raise ValueError("Residual delay uncertain. Reject alignment exports")
            report.update(
                status="alternative", residual_samples=0, frames=frames + abs(lag)
            )
    verify_inputs(root / "Inputs", hashes)
    if any(digest(p) != hashes[k] for k, p in sources.items()):
        raise ValueError("Input changed during alignment")
    with (root / "Alignment.json").open("x") as stream:
        json.dump(report, stream, allow_nan=False, indent=2)
    return report
