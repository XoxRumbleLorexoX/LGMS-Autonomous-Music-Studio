"""Local score conversions with private staging and exclusive publication."""
import os
import random
import tempfile
from pathlib import Path

from federation import request
from projects import media

CONVERSIONS = {
    "garageband_tab_to_midi": "tab_text",
    "garageband_arrange_tab_to_midi": "tab_text",
    "garageband_score_to_midi": "score_path",
    "garageband_score_spec_to_midi": "score_spec",
}


async def convert(tool, args):
    dst = media(args["output_path"])
    if dst.suffix.lower() not in {".mid", ".midi"} or dst.exists():
        raise ValueError("Choose a new MIDI destination")
    options = dict(args, open_in_garageband=False)
    if tool == "garageband_score_to_midi":
        path = media(args["score_path"])
        if path.suffix.lower() not in {".xml", ".musicxml"} or path.stat().st_size > 8_000_000:
            raise ValueError("Use a plain MusicXML export under 8 MB")
        options["score_path"] = str(path)
    with tempfile.TemporaryDirectory(dir=dst.parent) as folder:
        temp = Path(folder)/"converted.mid"
        options["output_path"] = str(temp)
        result = await request("extao15", tool, options)
        if result.get("isError"):
            raise ValueError("Conversion rejected by bridge")
        with temp.open("rb") as f:
            if f.read(4) != b"MThd":
                raise ValueError("Missing MIDI header")
        check = await request("extao15", "garageband_midi_info", {"path": str(temp)})
        if check.get("isError"):
            raise ValueError("Could not parse generated MIDI")
        os.link(temp, dst)
    return {"output": str(dst), "bytes": dst.stat().st_size, "verified": True}


def arrange_notes(notes: list[dict], intervals: list[int], grid: int = 0,
                  jitter: int = 0, velocity_range: int = 0, seed: int = 0) -> list[dict]:
    """Layer supplied notes by semitone intervals (include 0 for original), snap ticks and humanise."""
    if not (0 <= grid <= 7680 and 0 <= jitter <= 480 and 0 <= velocity_range <= 126
            and 1 <= len(intervals) <= 16 and len(notes)*len(intervals) <= 50000):
        raise ValueError("Invalid timing, layers or size")
    rng = random.Random(seed)
    result = []
    for note in notes:
        start = note["start"]
        if grid:
            start = (start + grid//2)//grid*grid
        start = max(0, start + rng.randint(-jitter, jitter))
        velocity = min(127, max(1, note["velocity"] + rng.randint(-velocity_range, velocity_range)))
        for interval in dict.fromkeys(intervals):
            pitch = note["pitch"] + interval
            if not 0 <= pitch <= 127:
                raise ValueError("Layer outside MIDI range")
            result.append(dict(note, start=start, velocity=velocity, pitch=pitch))
    return sorted(result, key=lambda n: n["start"])
