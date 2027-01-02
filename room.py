"""Offline room rendering on authorised local PCM copies."""

import math
import os
import tempfile
import wave
from pathlib import Path

import numpy as np
from scipy import signal
from scipy.io import wavfile

from bounce import digest
from engineering import db, pcm
from projects import media


def synthetic_room(rate, decay):
    """Decorrelated diffuse field with a shorter high-frequency decay and early reflections."""
    n = round(rate * decay)
    t = np.arange(n) / rate
    noise = np.random.default_rng(412).standard_normal((n, 2))
    low = signal.sosfilt(signal.butter(2, 2600, fs=rate, output="sos"), noise, axis=0)
    diffuse = low + (noise - low) * np.exp(-6 * t[:, None] / decay)
    response = (
        diffuse
        * (np.minimum(t / 0.025, 1) * np.exp(-math.log(1000) * t / decay))[:, None]
    )
    response /= np.linalg.norm(response, axis=0)
    for channel, delays in enumerate(((7, 17, 31, 43), (11, 19, 29, 47))):
        for delay, gain in zip(delays, (0.45, -0.31, 0.22, 0.16)):
            response[round(rate * delay / 1000), channel] += gain
    return response.astype(np.float32)


def energy(x):
    return sum(
        float(np.sum(np.square(x[i : i + 65536], dtype=np.float64)))
        for i in range(0, len(x), 65536)
    )


def validate_room(impulse, decay_s, predelay_ms, return_db):
    for value, low, high in (
        (decay_s, 0.2, 4),
        (predelay_ms, 0, 200),
        (return_db, -48, 0),
    ):
        if (
            not isinstance(value, (int, float))
            or isinstance(value, bool)
            or not low <= value <= high
        ):
            raise ValueError("Invalid room parameters")
    if impulse is not None and decay_s != 1.2:
        raise ValueError("Decay is set by the supplied impulse")


def convolution_reverb(
    source: str,
    destination: str,
    impulse: str | None = None,
    decay_s: float = 1.2,
    predelay_ms: float = 18,
    return_db: float = -16,
    wet_only: bool = False,
) -> dict:
    """Create a new PCM WAV with the complete room tail. Use a same-rate local mono/stereo
    impulse (up to 8 s) or a synthetic stereo room (decay_s 0.2–4). Predelay 0–200 ms.
    Return level -48..0 dB relative to dry total energy. wet_only prints an aligned effects stem.
    """
    validate_room(impulse, decay_s, predelay_ms, return_db)
    src, dst = media(source), media(destination)
    ir = media(impulse) if impulse is not None else None
    inputs = [src] if ir is None else [src, ir]
    if dst.exists() or any(p.suffix.lower() != ".wav" for p in [*inputs, dst]):
        raise ValueError("Use WAV inputs and an unused WAV destination")
    hashes = [digest(p) for p in inputs]
    rate, x = pcm(src)
    if ir is None:
        h = synthetic_room(rate, decay_s)
    else:
        with wave.open(str(ir)) as w:
            if w.getframerate() != rate or w.getnframes() > 8 * rate:
                raise ValueError("Supply a same-rate impulse up to 8 seconds")
        if hashes[0] == hashes[1]:
            raise ValueError("Provide a separate room impulse")
        hz, h = pcm(ir)
        if hz != rate or len(h) > 8 * rate:
            raise ValueError("Impulse changed")
    channels = max(x.shape[1], h.shape[1])
    delay = round(predelay_ms * rate / 1000)
    frames = len(x) + len(h) - 1 + delay
    if frames * channels > 32_000_000:
        raise ValueError("Limit the output to 32 million channel samples")
    x = np.broadcast_to(x, (len(x), channels))
    dry = energy(x)
    if dry == 0 or energy(h) == 0:
        raise ValueError("Silent input or impulse")
    y = np.zeros((frames, channels), np.float32)
    block = max(65536, len(h))
    for c in range(channels):
        kernel = h[:, c % h.shape[1]]
        for start in range(0, len(x), block):
            part = signal.fftconvolve(x[start : start + block, c], kernel)
            y[delay + start : delay + start + len(part), c] += part
    wet = energy(y)
    if not math.isfinite(wet) or wet < dry * energy(h) * 1e-12:
        raise ValueError("Insufficient room response")
    y *= math.sqrt(dry / wet) * 10 ** (return_db / 20)
    # Use a common trim so an isolated return can reproduce the mixed print.
    wet_peak = float(np.max(np.abs(y)))
    mix_peak = float(np.max(np.abs(y[len(x) :]), initial=0))
    for i in range(0, len(x), 65536):
        j = min(i + 65536, len(x))
        mix = y[i:j] + x[i:j]
        mix_peak = max(mix_peak, float(np.max(np.abs(mix))))
        if not wet_only:
            y[i:j] = mix
    peak = wet_peak if wet_only else mix_peak
    if not math.isfinite(peak) or peak < 1e-8:
        raise ValueError("Invalid or cancelled render")
    trim = min(1.0, 0.98 / max(mix_peak, wet_peak))
    y *= trim
    with tempfile.TemporaryDirectory(dir=dst.parent) as tmp:
        path = Path(tmp) / "room.wav"
        wavfile.write(path, rate, np.rint(y * 2147483648.0).astype(np.int32))
        hz, check = pcm(path)
        if (
            hz != rate
            or check.shape != y.shape
            or any(
                not np.allclose(
                    check[i : i + 65536], y[i : i + 65536], rtol=0, atol=1e-9
                )
                for i in range(0, frames, 65536)
            )
            or [digest(p) for p in inputs] != hashes
        ):
            raise ValueError("Input or output verification failed")
        checksum = digest(path)
        os.link(path, dst)
    return {
        "output": str(dst),
        "sha256": checksum,
        "source_sha256": hashes[0],
        "impulse_sha256": hashes[1] if ir else None,
        "synthetic_decay_s": None if ir else decay_s,
        "frames": frames,
        "channels": channels,
        "sample_rate": rate,
        "predelay_frames": delay,
        "tail_frames": frames - len(x),
        "return_db": return_db,
        "wet_only": wet_only,
        "sample_peak_dbfs": db(peak * trim),
        "safety_trim_db": db(trim),
    }


def _write_pair(folder, source, backing, effect):
    rate, x = pcm(source)
    hz, wet = pcm(Path(effect["output"]))
    if rate != hz or len(wet) != len(x) + effect["tail_frames"]:
        raise ValueError("Room geometry changed")
    bed = None
    if backing:
        hz, bed = pcm(backing)
        if hz != rate or len(bed) != len(x):
            raise ValueError("Align the backing and source to the same rate and length")
    channels = max(wet.shape[1], bed.shape[1] if bed is not None else 1)
    if len(wet) * channels > 32_000_000:
        raise ValueError("Room trial exceeds 32 million channel samples")
    dry = np.zeros((len(wet), channels), np.float32)
    dry[: len(x)] = x
    if bed is not None:
        dry[: len(x)] += bed
    dry *= 10 ** (effect["safety_trim_db"] / 20)
    del x, bed
    peak = max(float(np.max(np.abs(dry))), float(np.max(np.abs(dry + wet))))
    gain = min(1, 0.98 / max(peak, 1e-10))
    paths = [folder / "Dry.wav", folder / "Room.wav"]
    for i, path in enumerate(paths):
        if i:
            dry += wet
        with path.open("xb") as stream:
            wavfile.write(
                stream, rate, np.rint(dry * (gain * 2147483648.0)).astype(np.int32)
            )
    return paths, db(gain)


def room_comparison(
    source: str,
    backing: str | None = None,
    impulse: str | None = None,
    decay_s: float = 1.2,
    predelay_ms: float = 18,
    return_db: float = -16,
) -> dict:
    """Blindly audition a room return on a dry take or mix, optionally over an aligned backing.
    Use local PCM WAV files. Retain inputs through the vote. Only a real listener may choose.
    """
    import shutil

    from jobs import studio_preferences
    from listening import _compare

    style = studio_preferences().get("style", "").strip().casefold()

    src = media(source)
    bed = media(backing) if backing is not None else None
    inputs = [src]
    if bed is not None:
        inputs.append(bed)
    if impulse is not None:
        inputs.append(media(impulse))
    if any(p.suffix.lower() != ".wav" for p in inputs):
        raise ValueError("Room trials require PCM WAV inputs")
    hashes = {str(p): digest(p) for p in inputs}
    if len(set(hashes.values())) != len(inputs):
        raise ValueError("Choose distinct inputs")
    folder = Path(tempfile.mkdtemp(prefix="LGMS-Room-", dir=media(".")))
    try:
        effect = convolution_reverb(
            source,
            str(folder / "Return.wav"),
            impulse,
            decay_s,
            predelay_ms,
            return_db,
            True,
        )
        paths, trim = _write_pair(folder, src, bed, effect)
        hashes[effect["output"]] = effect["sha256"]
        info = {
            "style": style,
            "predelay_ms": predelay_ms,
            "files": hashes,
            "effect": effect,
            "bus_trim_db": trim,
            "source": str(src),
            "backing": str(bed) if bed else None,
            "impulse": str(media(impulse)) if impulse is not None else None,
        }
        return _compare(
            *paths, room_trial=info, mixer_hashes=[digest(p) for p in paths]
        )
    except BaseException:
        shutil.rmtree(folder, ignore_errors=True)
        raise
