"""Non-destructive PCM processing, no external dependencies."""
import wave
import struct
import math
from pathlib import Path

def normalize(source, destination, target_db=-1.0):
    source, destination = Path(source), Path(destination)
    if not math.isfinite(target_db) or not -60 <= target_db <= 0:
        raise ValueError("Target must be between -60 and 0 dBFS")
    with wave.open(str(source), "rb") as w:
        params = w.getparams()
        if params.sampwidth != 2:
            raise ValueError("Only 16-bit PCM supported")
        samples = [x[0] for x in struct.iter_unpack("<h", w.readframes(params.nframes))]
    peak = max(map(abs, samples), default=0)
    gain = 32767 * 10**(target_db/20) / peak if peak else 1
    with destination.open("xb") as f:
        with wave.open(f, "wb") as w:
            w.setparams(params)
            w.writeframes(b"".join(struct.pack("<h", max(-32768,min(32767,round(x*gain)))) for x in samples))
    return {"gain":gain,"output":str(destination)}
