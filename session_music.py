"""Local processing of saved, user-supplied GarageBand material."""
import asyncio
import json
import os
import tempfile
import uuid
from pathlib import Path

from composition import render
from federation import request
from inspection import _read_saved, inspect_project
from projects import fingerprint, local, snapshot, verify_session


def new_from_template(template: str) -> dict:
    """Start a new session from a saved, closed .band template. Keep all template contents."""
    inspect_project(template)
    return snapshot(template)


def compare_session(working: str) -> dict:
    """Compare saved metadata against the verified backup, ignoring unsaved UI edits."""
    work = local(working)
    verify_session(str(work))
    digest = fingerprint(work)
    before = inspect_project(str(work.parent / "Backup.band"))
    after = inspect_project(str(work))
    verified = verify_session(str(work))
    if digest != fingerprint(work):
        raise ValueError("Working package changed during comparison")
    keys = ("tempo", "bars_4_4_equivalent", "audio_regions", "midi_regions", "midi_notes")
    changes = {key: [before[key], after[key]] for key in keys if before[key] != after[key]}
    for kind in ("instrument", "audio"):
        counts = [sum(t["kind"] == kind for t in item["tracks"]) for item in (before, after)]
        if counts[0] != counts[1]:
            changes[kind + "_tracks"] = counts
    return {**verified, "saved_before_after": changes, "working_sha256": digest}


def _harmonize(notes, tonic, mode, steps):
    scales = {"major": (0, 2, 4, 5, 7, 9, 11), "minor": (0, 2, 3, 5, 7, 8, 10)}
    if mode not in scales or not 0 <= tonic <= 11 or not 1 <= abs(steps) <= 7:
        raise ValueError("Use tonic 0–11, major or natural minor and ±1–7 scale steps")
    scale = scales[mode]
    result = []
    ends = {}
    for n in sorted(notes, key=lambda item: item["tick"]):
        octave, degree = divmod(n["pitch"] - tonic, 12)
        if degree not in scale or n["channel"] == 9 or not 0 <= n["pitch"] <= 127:
            raise ValueError("Use in-key, pitched material without MIDI percussion")
        shift, index = divmod(scale.index(degree) + steps, 7)
        pitch = tonic + 12 * (octave + shift) + scale[index]
        if n["tick"] < 0 or n["length"] <= 0 or not 1 <= n["velocity"] <= 127:
            raise ValueError("Invalid source timing or velocity")
        start = (n["tick"] + 1) // 2
        end = max(start + 1, (n["tick"] + n["length"] + 1) // 2)
        key = (pitch, n["channel"])
        if start < ends.get(key, 0):
            raise ValueError("Overlapping same-pitch notes in harmony")
        ends[key] = end
        result.append(dict(start=start, duration=end-start, pitch=pitch,
                           velocity=max(1, round(n["velocity"] * .8)), channel=n["channel"]))
    return result


async def region_harmony(working: str, region: int, tonic: int, mode: str, steps: int = 2) -> dict:
    """Build a separate region-relative harmony MIDI from a verified saved copy. Region is 1-based.
    Tonic is C=0 through B=11. Use major or minor and signed scale steps (2 is a third above).
    No auto-import. Notes and recordings stay local.
    """
    if region < 1:
        raise ValueError("Region numbers start at one")
    work = local(working)
    await asyncio.to_thread(verify_session, str(work))
    digest = await asyncio.to_thread(fingerprint, work)
    data = await asyncio.to_thread(_read_saved, str(work), False, region)
    if not data["tempo"]:
        raise ValueError("Missing project tempo")
    notes = _harmonize(data["notes"], tonic, mode, steps)
    destination = work.parent / ("Harmony-" + uuid.uuid4().hex + ".mid")
    with tempfile.TemporaryDirectory(dir=work.parent) as tmp:
        path = Path(tmp) / "layer.mid"
        render(notes, path, data["tempo"])
        result = await request("extao15", "garageband_midi_info", {"path": str(path)})
        if result.get("isError"):
            raise ValueError("Harmony MIDI did not parse")
        info = json.loads(result["content"][0]["text"])["data"]
        if info["header"] != "MThd" or info["tracks"] != 1 or info["note_on_count"] != len(notes):
            raise ValueError("Harmony MIDI failed verification")
        await asyncio.to_thread(verify_session, str(work))
        if digest != await asyncio.to_thread(fingerprint, work):
            raise ValueError("Working copy changed while generating harmony")
        os.link(path, destination)
    return {"output": str(destination), "notes": len(notes), "tempo": data["tempo"],
            "region": region, "timing": "relative to region start", "imported": False}
