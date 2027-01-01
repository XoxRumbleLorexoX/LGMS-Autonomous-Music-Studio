"""Lossless GarageBand bounce -> measured candidate -> exclusive publication."""
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import wave
from pathlib import Path

from engineering import loudness, render_audio
from projects import media


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def inspect_audio(path):
    formats = {".aif": "aiff", ".aiff": "aiff", ".wav": "wav"}
    fmt = formats.get(path.suffix.lower())
    if not fmt or not path.is_file():
        raise ValueError("Choose an existing standalone AIFF or PCM WAV file")
    result = subprocess.run(["ffprobe", "-v", "error", "-protocol_whitelist", "file",
                             "-f", fmt, "-select_streams", "a:0", "-show_entries",
                             "stream=codec_name,sample_rate,channels,duration_ts,time_base",
                             "-of", "json", str(path)], capture_output=True, check=True, timeout=30)
    info = json.loads(result.stdout)["streams"][0]
    rate = int(info["sample_rate"])
    if (info["channels"] not in (1, 2) or not 8000 <= rate <= 192000 or
            not info["codec_name"].startswith("pcm_") or info["time_base"] != f"1/{rate}"):
        raise ValueError("Expected uncompressed mono/stereo audio at 8–192 kHz")
    frames = int(info["duration_ts"])
    if not rate <= frames <= rate*1200:
        raise ValueError("Use a bounce lasting 1 second to 20 minutes")
    return {"rate": rate, "channels": info["channels"], "frames": frames, "format": fmt}


def standard_pcm(path, output, info):
    """Write a conventional PCM header for Python 3.11, preserving 24-bit detail."""
    raw = output.with_suffix(".raw")
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-xerror", "-n",
                    "-protocol_whitelist", "file", "-f", info["format"], "-i", str(path),
                    "-map", "0:a:0", "-f", "s24le", str(raw)], check=True, timeout=600,
                   capture_output=True)
    if raw.stat().st_size != info["frames"]*info["channels"]*3:
        raise ValueError("Decoded audio length differs from container")
    with raw.open("rb") as src, wave.open(str(output), "wb") as dest:
        dest.setparams((info["channels"], 3, info["rate"], info["frames"], "NONE", "PCM"))
        while block := src.read(6*65536):
            dest.writeframesraw(block)
    raw.unlink()


def master_bounce(source: str, destination: str, target_lufs: float = -16) -> dict:
    """Measure and level an existing AIFF/WAV bounce, then verify a new 24-bit WAV.
    The default is a preview target. No uploads, mix edits or source replacement.
    """
    src, dst = media(source), media(destination)
    if dst.suffix.lower() != ".wav" or not -30 <= target_lufs <= -10:
        raise ValueError("Use a new WAV path and -30 to -10 LUFS")
    if dst.exists():
        raise FileExistsError(dst)
    if not all(shutil.which(tool) for tool in ("ffprobe", "ffmpeg")):
        raise RuntimeError("Both FFmpeg and FFprobe are needed")
    info = inspect_audio(src)
    if shutil.disk_usage(dst.parent).free < info["frames"]*info["channels"]*3*5:
        raise ValueError("Insufficient free disk space for staging and verification")
    original = digest(src)
    with tempfile.TemporaryDirectory(dir=dst.parent) as tmp:
        pcm = Path(tmp)/"input.wav"
        candidate = Path(tmp)/"candidate.wav"
        verified = Path(tmp)/"verified.wav"
        standard_pcm(src, pcm, info)
        before = loudness(str(pcm))
        render = render_audio(str(pcm), str(candidate), target_lufs=target_lufs)
        actual = inspect_audio(candidate)
        if (info["rate"] != actual["rate"] or info["channels"] != actual["channels"]
                or abs(info["frames"]-actual["frames"]) > info["rate"]*0.01):
            raise ValueError("Output rate, channel count or duration changed")
        standard_pcm(candidate, verified, actual)
        after = loudness(str(verified))
        if abs(after["lufs"]-target_lufs) > 0.5 or after["dbtp"] > -1:
            raise ValueError("Final output failed loudness or peak tolerance")
        if original != digest(src):
            raise ValueError("Source changed during render")
        checksum = digest(verified)
        os.link(verified, dst)
    return {"before": before, "after": after, "output": str(dst), "passes": render["passes"],
            "sample_rate": actual["rate"], "channels": actual["channels"],
            "duration_seconds": actual["frames"]/actual["rate"], "output_sha256": checksum,
            "source_unchanged": True}
