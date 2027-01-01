"""Local PCM analysis and mastering. No media URLs or arbitrary filter strings."""
import json
import math
import re
import shutil
import subprocess
import tempfile
import wave
from pathlib import Path

import numpy as np
from scipy import signal
from scipy.io import wavfile

from projects import media


def pcm(path):
    with wave.open(str(path)) as w:
        if w.getnchannels() not in (1, 2) or not 8000 <= w.getframerate() <= 192000:
            raise ValueError("Expected mono or stereo PCM, 8–192 kHz")
        if not 0 < w.getnframes() * w.getnchannels() <= 64_000_000:
            raise ValueError("Empty or oversized PCM")
        rate, samples = wavfile.read(path)
        if len(samples) != w.getnframes():
            raise ValueError("Truncated WAV")
    x = samples.astype(np.float32)
    if samples.dtype == np.uint8:
        x -= 128
    return rate, x.reshape(len(x), -1) / float(2 ** (samples.itemsize * 8 - 1))


def db(x):
    return 20 * math.log10(max(float(x), 1e-10))


def profile(path: str) -> dict:
    """Measure crest factor, phase correlation, spectrum and approximate onset tempo."""
    rate, x = pcm(media(path))
    rms = np.sqrt(np.mean(x*x))
    peak = np.max(np.abs(x))
    correlation = None
    if x.shape[1] == 2 and np.all(np.std(x, axis=0) > 1e-8):
        correlation = float(np.corrcoef(x.T)[0, 1])
    # Analyse the stronger channel to avoid anti-phase cancellation.
    y = x[:, np.argmax(np.mean(x*x, axis=0))]
    f, power = signal.welch(y[:rate*60], rate, nperseg=min(len(y), 16384))
    edges = [20, 80, 250, 1000, 4000, 10000, 20000]
    bands = {f"{a}-{b}": float(power[(f >= a) & (f < b)].sum()/max(power.sum(), 1e-20))
             for a, b in zip(edges, edges[1:]) if a < rate/2}
    step = rate // 100
    blocks = y[:len(y)//step*step].reshape(-1, step)
    tempo = None
    if len(blocks) >= 400:
        onset = np.maximum(0, np.diff(np.sqrt(np.mean(blocks**2, axis=1))))
        onset -= onset.mean()
        corr = signal.correlate(onset, onset, method="fft")[len(onset)-1:]
        lag = 30 + int(np.argmax(corr[30:101]))
        if corr[0] > 0 and corr[lag] > 0.2*corr[0]:
            tempo = round(60*rate/step/lag, 1)
    return {"peak_dbfs": db(peak), "rms_dbfs": db(rms), "crest_db": db(peak)-db(rms),
            "correlation": correlation, "phase_warning": correlation is not None and correlation < 0,
            "band_power_fractions": bands, "estimated_bpm": tempo}


def compare_versions(first: str, second: str) -> dict:
    """Compare two exported WAVs. Spectral overlap suggests potential masking only."""
    a, b = profile(first), profile(second)
    overlap = sum(min(v, b["band_power_fractions"].get(k, 0))
                  for k, v in a["band_power_fractions"].items())
    return {"first": a, "second": b, "spectral_overlap": overlap,
            "delta_rms_db": b["rms_dbfs"] - a["rms_dbfs"]}


def ffmpeg(path, filters, *args):
    exe = shutil.which("ffmpeg")
    if not exe:
        raise RuntimeError("Install FFmpeg locally for loudness and rendering")
    return subprocess.run([exe, "-nostdin", "-hide_banner", "-n", "-protocol_whitelist",
                           "file", "-f", "wav", "-i", str(path), "-af", filters, *args],
                          check=True, timeout=600, capture_output=True, text=True).stderr


def loudness(path: str) -> dict:
    """Measure integrated LUFS, loudness range and true peak using FFmpeg loudnorm."""
    log = ffmpeg(media(path), "loudnorm=print_format=json", "-f", "null", "-")
    data = json.loads(log[log.rindex("{"):log.rindex("}")+1])
    values = [float(data[k]) for k in ("input_i", "input_tp", "input_lra")]
    if not all(map(math.isfinite, values)):
        raise ValueError("No measurable programme loudness")
    return dict(zip(("lufs", "dbtp", "lra"), values))


def render_audio(source: str, destination: str, gain_db: float = 0, bass_db: float = 0,
                 treble_db: float = 0, compress: bool = False, delay_ms: int = 0,
                 reverb: bool = False, saturate: bool = False, target_lufs: float | None = None,
                 pan: float = 0, fade_seconds: float = 0) -> dict:
    """Process WAV into a new WAV/AIFF/MP3/M4A. Optionally refine LUFS twice after encoding."""
    src, dst = media(source), media(destination)
    codecs = {".wav": "pcm_s24le", ".aiff": "pcm_s24be", ".mp3": "libmp3lame", ".m4a": "aac"}
    codec = codecs[dst.suffix.lower()]
    if dst.exists() or dst.is_symlink():
        raise FileExistsError(dst)
    if not (all(-18 <= x <= 18 for x in (gain_db, bass_db, treble_db)) and
            -1 <= pan <= 1 and 0 <= delay_ms <= 2000 and 0 <= fade_seconds <= 60):
        raise ValueError("Invalid effect setting")
    with wave.open(str(src)) as w:
        rate = w.getframerate()
        channels = w.getnchannels()
    chain = [f"volume={gain_db}dB", f"bass=g={bass_db}", f"treble=g={treble_db}"]
    if pan:
        if channels != 2:
            raise ValueError("Balance requires stereo")
        chain.append(f"pan=stereo|c0={min(1,1-pan)}*c0|c1={min(1,1+pan)}*c1")
    if compress:
        chain.append("acompressor=threshold=0.125:ratio=3:attack=12:release=150")
    if delay_ms:
        chain.append(f"aecho=0.8:0.8:{delay_ms}:0.35")
    if reverb:
        chain.append("aecho=0.8:0.7:29|43|71|113|157:0.32|0.26|0.2|0.14|0.09")
    if saturate:
        chain.append("asoftclip=type=tanh")
    if fade_seconds:
        chain.append(f"afade=t=in:d={fade_seconds}")
    stats = None
    with tempfile.TemporaryDirectory(dir=dst.parent) as tmp:
        output = Path(tmp)/("mix"+dst.suffix.lower())
        level = target_lufs
        if level is not None and not -30 <= level <= -10:
            raise ValueError("Target must be -30 to -10 LUFS")
        for attempt in range(1, 4):
            effects = chain.copy()
            if level is not None:
                effects.append(f"loudnorm=I={level}:TP=-2:LRA=11")
            effects.append(f"aresample={rate}")
            ffmpeg(src, ",".join(effects), "-c:a", codec, str(output))
            if level is None:
                break
            # Decode the actual output, including lossy codec changes.
            check = Path(tmp)/f"check{attempt}.wav"
            subprocess.run([shutil.which("ffmpeg"), "-nostdin", "-v", "error", "-n", "-i",
                            str(output), "-c:a", "pcm_s24le", str(check)], check=True, timeout=600)
            stats = loudness(str(check))
            error = target_lufs - stats["lufs"]
            if abs(error) <= 0.5 and stats["dbtp"] <= -1:
                break
            if attempt == 3:
                raise ValueError(f"Master failed release thresholds: {stats}")
            level = min(-6, max(-36, level + error))
            output.unlink()
        if not output.stat().st_size:
            raise ValueError("Empty output")
        import os
        os.link(output, dst)
    return {"output": str(dst), "passes": attempt, "measurement": stats}


def render_queue(jobs: list[dict]) -> list:
    """Render up to ten local jobs sequentially, reporting individual failures."""
    if len(jobs) > 10:
        raise ValueError("Maximum ten jobs")
    results = []
    for job in jobs:
        try:
            results.append(render_audio(**job))
        except Exception as exc:
            results.append({"error": type(exc).__name__, "detail": str(exc)[:240]})
    return results
