"""Frame-accurate local PCM loop extraction without resampling."""
import os
import tempfile
import wave
from fractions import Fraction
from pathlib import Path

from bounce import digest
from projects import media


def export_loop(source: str, destination: str, bpm: float, start_beat: float,
                beats: float, repeats: int = 1) -> dict:
    """Export a new WAV from local mono/stereo PCM. Beats count quarter notes from zero at fixed BPM.
    Preserves samples, including any discontinuity at a loop boundary. No automatic fades.
    """
    src, dst = media(source), media(destination)
    if (src.suffix.lower() != ".wav" or dst.suffix.lower() != ".wav"
            or not src.is_file() or dst.exists()):
        raise ValueError("Choose an existing WAV and a fresh WAV destination")
    if not (20 <= bpm <= 300 and 0 <= start_beat <= 100000 and 0 < beats <= 1024
            and type(repeats) is int and 1 <= repeats <= 128):
        raise ValueError("Invalid beat range, tempo or repeats")
    original = digest(src)
    with tempfile.TemporaryDirectory(dir=dst.parent) as tmp:
        staged = Path(tmp)/"loop.wav"
        with wave.open(str(src), "rb") as reader:
            channels, width, rate, frames = reader.getparams()[:4]
            if channels not in (1, 2) or width not in (2, 3, 4) or not 8000 <= rate <= 192000:
                raise ValueError("Require 16/24/32 bit mono or stereo PCM")
            step = Fraction(rate*60) / Fraction(str(bpm))
            start = round(Fraction(str(start_beat)) * step)
            length = Fraction(str(beats)) * step
            edges = [round(i*length) for i in range(repeats+1)]
            sizes = [b-a for a,b in zip(edges, edges[1:])]
            if min(sizes) < 1 or start+max(sizes) > frames or edges[-1] > rate*1200:
                raise ValueError("Loop outside source, too short or longer than 20 minutes")
            with wave.open(str(staged), "wb") as writer:
                writer.setparams((channels, width, rate, edges[-1], "NONE", "PCM"))
                for size in sizes:
                    reader.setpos(start)
                    while size:
                        block = min(size, 65536)
                        data = reader.readframes(block)
                        if len(data) != block*channels*width:
                            raise ValueError("Truncated source")
                        writer.writeframesraw(data)
                        size -= block
        with wave.open(str(staged), "rb") as check:
            if check.getparams()[:4] != (channels, width, rate, edges[-1]):
                raise RuntimeError("Incorrect loop format or duration")
            check.setpos(edges[-1]-1)
            if len(check.readframes(1)) != channels*width:
                raise RuntimeError("Missing last frame")
        if digest(src) != original:
            raise RuntimeError("Source changed during export")
        checksum = digest(staged)
        os.link(staged, dst)
    return {"output": str(dst), "frames": edges[-1], "start_frame": start,
            "sample_rate": rate, "repeats": repeats, "sha256": checksum}
