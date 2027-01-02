"""Local playback stress tests. These are synthetic listening aids, never device measurements."""

import shutil
import wave

import numpy as np
from scipy import signal

from bounce import digest

PROFILES = {
    "Headphones": (
        "Direct channels with no crossfeed",
        "Listen for hard panning and exposed clicks.",
    ),
    "StudioMonitors": (
        "40 Hz high-pass and 12% opposite-channel feed delayed by 0.3 ms",
        "Check the centre and stereo image.",
    ),
    "Earbuds": (
        "150 Hz high-pass to approximate a loose seal",
        "Check whether the bass line remains clear.",
    ),
    "Mobile": (
        "Mono through a 450 Hz to 6 kHz band-pass",
        "Listen for lost hooks and buried vocals.",
    ),
    "Car": (
        "Low frequencies below 120 Hz boosted with a parallel low-pass",
        "Listen for bass masking the lead.",
    ),
    "Room": (
        "Early reflections at 17, 29 and 43 ms",
        "Check whether syllables and transients blur.",
    ),
}


def _excerpt(x, rate):
    """Choose the highest-energy 15 seconds on a one-second grid including the last possible start."""
    size = min(len(x), rate * 15)
    if size == len(x):
        return 0, x
    starts = list(range(0, len(x) - size + 1, rate))
    if starts[-1] != len(x) - size:
        starts.append(len(x) - size)
    edges = sorted(set(starts) | {i + size for i in starts})
    energies = {0: 0.0}
    last = 0
    for edge in edges[1:]:
        energies[edge] = energies[last] + float(
            np.sum(np.square(x[last:edge], dtype=np.float64))
        )
        last = edge
    start = max(starts, key=lambda i: energies[i + size] - energies[i])
    return start, x[start : start + size]


def simulate(name, x, rate):
    def filt(cut, kind, samples=x):
        sos = signal.butter(3, cut, btype=kind, fs=rate, output="sos")
        return signal.sosfilt(sos, samples, axis=0)

    if name == "Headphones":
        return x.copy()
    if name == "StudioMonitors":
        y = filt(40, "highpass")
        if y.shape[1] == 2:
            delay = round(rate * 0.0003)
            y[delay:] += 0.12 * y[:-delay, ::-1].copy()
            y /= 1.12
        return y
    if name == "Earbuds":
        return filt(150, "highpass")
    if name == "Mobile":
        return filt([450, 6000], "bandpass", x.mean(axis=1, keepdims=True))
    if name == "Car":
        low = signal.butter(3, 120, btype="lowpass", fs=rate, output="sos")
        return x + 0.5 * signal.sosfiltfilt(low, x, axis=0)
    if name == "Room":
        y = x.copy()
        for ms, weight in ((17, 0.22), (29, 0.14), (43, 0.09)):
            n = round(rate * ms / 1000)
            y[n:] += weight * x[:-n, ::-1]
        return y
    raise ValueError("Unknown simulation")


def render_checks(folder, x, rate, source):
    start, clip = _excerpt(x, rate)
    # Include pre-roll for filter state. Fade only at boundaries cut out of the song.
    left = max(0, start - rate)
    excerpt = x[left : start + len(clip)].astype(np.float64)
    fade = np.linspace(0, 1, round(rate * 0.01))[:, None]
    root = folder / "Playback"
    if shutil.disk_usage(folder).free < clip.size * 2 * len(PROFILES) + 65536:
        raise ValueError("Insufficient space for playback checks")
    root.mkdir(mode=0o700)
    checks = {}
    for name in PROFILES:
        samples = simulate(name, excerpt, rate)[start - left :]
        if start:
            samples[: len(fade)] *= fade
        if start + len(clip) < len(x):
            samples[-len(fade) :] *= fade[::-1]
        peak = float(np.max(abs(samples)))
        if not np.isfinite(peak):
            raise ValueError("Nonfinite playback signal")
        trim = min(1.0, 0.95 / max(peak, 1e-12))
        pcm = np.rint(samples * trim * 32767).astype("<i2").tobytes()
        path = root / (name + ".wav")
        with path.open("xb") as stream, wave.open(stream, "wb") as wav:
            wav.setparams((samples.shape[1], 2, rate, len(clip), "NONE", "PCM"))
            wav.writeframes(pcm)
        with wave.open(str(path), "rb") as wav:
            if wav.readframes(len(clip)) != pcm:
                raise ValueError("Playback check readback failed")
        decoded = np.frombuffer(pcm, dtype="<i2").astype(np.float64) / 32768
        rms = float(np.sqrt(np.mean(decoded**2)))
        checks[name] = {
            "silent": rms == 0,
            "rms_dbfs": round(float(20 * np.log10(rms)), 2) if rms else None,
            "sha256": digest(path),
            "trim_db": round(20 * np.log10(trim), 3),
            "channels": samples.shape[1],
        }
    ref = checks["Headphones"]["rms_dbfs"]
    for stats in checks.values():
        level = stats["rms_dbfs"]
        stats["change_db"] = (
            round(level - ref, 2) if level is not None and ref is not None else None
        )
    result = {
        "kind": "simulation",
        "source": source.name,
        "source_sha256": digest(source),
        "start_frame": start,
        "frames": len(clip),
        "rate": rate,
        "profiles": checks,
    }
    verify_checks(folder, result, source)
    return result


def verify_checks(folder, result, source):
    root = folder / "Playback"
    if (
        root.is_symlink()
        or result["kind"] != "simulation"
        or source.name != result["source"]
        or digest(source) != result["source_sha256"]
        or set(result["profiles"]) != set(PROFILES)
    ):
        raise ValueError("Invalid playback simulation evidence")
    with wave.open(str(source), "rb") as wav:
        rate = wav.getframerate()
        channels = wav.getnchannels()
        frames = min(wav.getnframes(), rate * 15)
        if (
            rate != result["rate"]
            or frames != result["frames"]
            or type(result["start_frame"]) is not int
            or not 0 <= result["start_frame"] <= wav.getnframes() - frames
        ):
            raise ValueError("Invalid playback range")
    for name, record in result["profiles"].items():
        path = root / (name + ".wav")
        if path.is_symlink() or not path.is_file() or digest(path) != record["sha256"]:
            raise ValueError("Playback simulation changed")
        count = 1 if name == "Mobile" else channels
        with wave.open(str(path), "rb") as wav:
            if record["channels"] != count or wav.getparams()[:4] != (
                count,
                2,
                rate,
                frames,
            ):
                raise ValueError("Unexpected playback format")
