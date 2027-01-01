"""Local score conversions with private staging and exclusive publication."""
import json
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


async def convert(tool, args, expected=None):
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
        info = json.loads(check["content"][0]["text"])["data"]
        if info.get("header") != "MThd" or info["tracks"] != info["track_chunks"]:
            raise ValueError("Inconsistent MIDI structure")
        if expected:
            plan, count, meter = expected
            markers = [(m["name"], m["tick"]) for m in info["markers"]]
            signature = info["time_signature"]
            if (markers != [(m["name"], m["start_tick"]) for m in plan]
                    or info["note_on_count"] != count or not info["key_signature"]
                    or f'{signature["beats"]}/{signature["beat_type"]}' != meter):
                raise ValueError("Rendered MIDI did not match arrangement")
        os.link(temp, dst)
    return {"output": str(dst), "bytes": dst.stat().st_size, "verified": True,
            "metadata": {k: info[k] for k in ("note_on_count","tracks","time_signature","key_signature","markers")}}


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


def plan_sections(sections: list[dict], meter: str = "4/4", bpm: int = 120) -> list[dict]:
    """Expand named sections with bars and optional repeat into a 480 PPQ timeline."""
    import re
    if not re.fullmatch(r"[1-9][0-9]?/(1|2|4|8|16|32)", meter) or not 20 <= bpm <= 300:
        raise ValueError("Invalid time signature or tempo")
    numerator, denominator = map(int, meter.split("/"))
    bar_ticks = numerator * 1920 // denominator
    plan = []
    cursor = 0
    for section in sections:
        name = section["name"]
        bars, repeat = section["bars"], section.get("repeat", 1)
        if not isinstance(name, str) or not name.strip() or len(name) > 80:
            raise ValueError("Expected a section name")
        if type(bars) is not int or type(repeat) is not int or not (1 <= bars <= 512 and 1 <= repeat <= 128):
            raise ValueError("Invalid section length or repeats")
        for n in range(repeat):
            end = cursor + bars * bar_ticks
            if end > 20_000_000 or len(plan) >= 512:
                raise ValueError("Arrangement too long")
            plan.append({"name": name if repeat == 1 else f"{name} {n+1}",
                         "start_tick": cursor, "end_tick": end,
                         "start_seconds": cursor / (8*bpm), "end_seconds": end / (8*bpm)})
            cursor = end
    if not plan:
        raise ValueError("No sections")
    return plan


async def arrange_score(sections: list[dict], parts: list[dict], destination: str,
                        key: str, meter: str = "4/4", bpm: int = 120) -> dict:
    """Render named parts with clips keyed by section name. Events use start and duration
    in quarter notes and pitch (MIDI int) or pitches (chord). Missing clips are rests.
    A part may specify a GM program or percussion=true. Key sets metadata only.
    """
    plan = plan_sections(sections, meter, bpm)
    names = [s["name"] for s in sections]
    if len(set(names)) != len(names) or not 1 <= len(parts) <= 16 or not key.strip():
        raise ValueError("Use unique sections, 1–16 parts and an explicit key")
    spec = {"bpm": bpm, "key_signature": key, "time_signature": meter, "parts": []}
    count = 0
    for part in parts:
        clips = part["clips"]
        if set(clips) - set(names):
            raise ValueError("Clip has no matching section")
        track = {"name": part["name"], "percussion": part.get("percussion", False), "sections": []}
        if "program" in part:
            track["program"] = part["program"]
        for section in sections:
            notes = []
            length = plan_sections([section], meter, bpm)[0]["end_tick"]/480
            for event in clips.get(section["name"], []):
                start, duration = event["start"], event["duration"]
                if not (0 <= start < length and 1/480 <= duration <= length-start):
                    raise ValueError("Event outside section")
                pitches = event.get("pitches", [event.get("pitch")])
                if not pitches or any(type(x) is not int or not 0 <= x <= 127 for x in pitches):
                    raise ValueError("Expected MIDI pitches")
                count += len(pitches) * section.get("repeat", 1)
                if count > 50000:
                    raise ValueError("Too many notes")
                notes.append(dict(start=start, duration=duration, pitches=pitches,
                                  velocity=event.get("velocity", 90)))
            # An absolute rest fixes the next section start even for sparse tracks.
            notes.append(dict(rest=True, start=0, duration=length))
            track["sections"].append(dict(name=section["name"], repeat=section.get("repeat", 1), notes=notes))
        spec["parts"].append(track)
    if not count:
        raise ValueError("No notes")
    return await convert("garageband_score_spec_to_midi",
                         {"score_spec": spec, "output_path": destination}, (plan, count, meter))
