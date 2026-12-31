import math
import wave
from pathlib import Path

def measure(path: Path) -> dict:
    with wave.open(str(path), "rb") as w:
        channels, width, rate, frames = w.getnchannels(), w.getsampwidth(), w.getframerate(), w.getnframes()
        if width not in (1, 2, 3, 4) or not frames:
            raise ValueError("Unsupported or empty PCM WAV")
        scale = 2 ** (8 * width - 1)
        count = clips = 0
        peak = squares = total = 0.0
        while data := w.readframes(8192):
            for i in range(0, len(data), width):
                raw = int.from_bytes(data[i:i+width], "little", signed=width != 1)
                if width == 1:
                    raw -= 128
                x = raw / scale
                peak = max(peak, abs(x))
                squares += x*x
                total += x
                clips += int(raw in (-scale, scale-1))
                count += 1
        if not count:
            raise ValueError("No samples")
        db = lambda x: 20*math.log10(x) if x else None
        return {"channels": channels, "sample_rate": rate, "duration_seconds": frames/rate,
                "peak_dbfs": db(peak), "rms_dbfs": db(math.sqrt(squares/count)),
                "dc_offset": total/count, "full_scale_samples": clips}
