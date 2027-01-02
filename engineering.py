"""Local PCM analysis and mastering. No media URLs or arbitrary filter strings."""
import json
import math
import shutil
import subprocess
import tempfile
import wave
from pathlib import Path

import numpy as np
from scipy import signal
from scipy.io import wavfile

from projects import media
from vendor.svedki.analysis.gbanalyze import loudness as meters, tonality, rhythm, percussive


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
    sample = x[:rate*60]
    timing = rhythm.tempo(sample, rate)
    return {"peak_dbfs": db(peak), "rms_dbfs": db(rms), "crest_db": db(peak)-db(rms),
            "correlation": correlation, "phase_warning": correlation is not None and correlation < 0,
            "band_power_fractions": bands, "estimated_bpm": timing["bpm"],
            "first_minute": {"tempo": timing, "tonality": tonality.estimate_key(sample, rate),
                             "levels": meters.levels(sample, rate),
                             "lufs": meters.integrated_lufs(sample, rate),
                             "percussion": percussive.drum_balance(sample, rate)}}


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
    """Process WAV into a new WAV/AIFF/MP3/M4A. Allow at most two measured renders for a LUFS target."""
    src, dst = media(source), media(destination)
    codecs = {".wav": "pcm_s24le", ".aiff": "pcm_s24be", ".aif": "pcm_s24be", ".mp3": "libmp3lame", ".m4a": "aac"}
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
        for attempt in range(1, 3):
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
            if attempt == 2 or abs(error)<=0.5 or min(-6,max(-36,level+error))==level:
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


def pitch_trace(path: str, offset: float = 0, seconds: float = 15) -> dict:
    """Estimate dominant monophonic pitches and quiet-frame floor for up to 30 seconds."""
    if offset < 0 or not 0.1 <= seconds <= 30:
        raise ValueError("Invalid selection")
    rate, x = pcm(media(path))
    segment = x[round(offset*rate):round((offset+seconds)*rate)]
    if len(segment) < rate//10:
        raise ValueError("Selection too short")
    y = segment[:, np.argmax(np.mean(segment**2, axis=0))]
    y = signal.resample_poly(y, 8000, rate)
    frames, levels = [], []
    for i in range(0, len(y)-639, 320):
        frame = y[i:i+640].astype(float)
        frame -= frame.mean()
        levels.append(db(np.sqrt(np.mean(frame**2))))
        if levels[-1] < -55:
            continue
        ac = signal.correlate(frame, frame, method="fft")[639:]
        peaks = signal.find_peaks(ac[:135], height=0.6*ac[0])[0]
        peaks = peaks[peaks >= 7]
        if not len(peaks):
            continue
        lag = int(peaks[0])
        a, b, c = ac[lag-1:lag+2]
        hz = 8000/(lag + 0.5*(a-c)/(a-2*b+c))
        frames.append({"seconds": round(offset+i/8000, 3), "hz": round(float(hz), 2),
                       "midi": round(69+12*math.log2(hz/440))})
    return {"pitches": frames, "quiet_decile_dbfs": float(np.percentile(levels,10))}


def separate_components(source: str) -> dict:
    """Split up to 60 seconds into harmonic and percussive WAVs, not instrument stems."""
    from scipy.ndimage import median_filter
    rate, x = pcm(media(source))
    if not 2048 <= len(x) <= min(60*rate, 3000000):
        raise ValueError("Select a shorter clip (2048 to 3M frames, max 60 s)")
    harmonic = np.zeros_like(x)
    for ch in range(x.shape[1]):
        _, _, z = signal.stft(x[:, ch], rate, nperseg=2048, noverlap=1536)
        h = median_filter(abs(z), size=(1,17))**2
        p = median_filter(abs(z), size=(17,1))**2
        _, y = signal.istft(z*h/(h+p+1e-20), rate, nperseg=2048, noverlap=1536)
        harmonic[:, ch] = y[:len(x)]
    folder = Path(tempfile.mkdtemp(prefix="Split-", dir=media(source).parent))
    result = {}
    for name, data in (("harmonic", harmonic), ("percussive", x-harmonic)):
        output = folder/(name+".wav")
        wavfile.write(output, rate, np.clip(np.rint(data*32768),-32768,32767).astype("int16"))
        result[name] = str(output)
    return result


def duck_track(source: str, trigger: str, destination: str, depth_db: float = 6,
               threshold_db: float = -24, release_ms: int = 180) -> dict:
    """Apply external sidechain ducking to aligned equal-rate WAV tracks."""
    if not (0 <= depth_db <= 30 and -80 <= threshold_db < 0 and 5 <= release_ms <= 2000):
        raise ValueError("Invalid ducking controls")
    rate, x = pcm(media(source))
    other, y = pcm(media(trigger))
    out = media(destination)
    if rate != other or len(x) != len(y) or out.suffix.lower() != ".wav":
        raise ValueError("Use aligned tracks and a WAV destination")
    active = np.max(abs(y),axis=1) > 10**(threshold_db/20)
    last = np.maximum.accumulate(np.where(active, np.arange(len(y)), -1))
    decay = np.where(last < 0, 0, np.exp(-(np.arange(len(y))-last)/(rate*release_ms/1000)))
    gain = 10**(-depth_db*decay/20)
    with out.open("xb") as stream:
        wavfile.write(stream, rate, np.clip(np.rint(x*gain[:,None]*32768),-32768,32767).astype("int16"))
    return {"output": str(out), "max_reduction_db": -db(np.min(gain))}
