"""Create separate, verified MIDI timing alternatives for saved sessions."""

import hashlib
import json
import tempfile
import uuid
from collections import defaultdict
from pathlib import Path

from composition import render
from inspection import _read_saved
from projects import local, session_identity
from timing_review import PPQ, analyse_timing


def _plan(data, grid, strength):
    if type(strength) is not int or not 1 <= strength <= 100:
        raise ValueError("Use an integer strength from 1 to 100 percent")
    report = analyse_timing(data, grid)
    notes = [dict(n) for n in data["notes"]]
    groups = defaultdict(list)
    ends = {}
    for n in sorted(notes, key=lambda item: item["tick"]):
        key = n["channel"], n["pitch"]
        end = n["tick"] + n["length"]
        if n["length"] <= 0 or end > data["length"] or n["tick"] < ends.get(key, 0):
            raise ValueError("Use in-region notes without same-pitch overlaps")
        ends[key] = end
        groups[n["tick"]].append(n)

    if len({n["channel"] for n in notes}) != 1:
        raise ValueError("Choose a single MIDI channel")
    moves, held = [], []
    for row in report["findings"]:
        tick = row["tick"]
        delta = -round(row["difference_ticks"] * strength / 100)
        group = groups[tick]
        latest = max(n["tick"] + n["length"] for n in group)
        start = tick + min(0, delta)
        stop = latest + max(0, delta)
        if row["confidence"] != "high":
            reason = "insufficient consistent repetitions"
        elif not delta:
            reason = "below one tick"
        elif start < 0 or stop > data["length"]:
            reason = "region boundary"
        elif any(n["tick"] < stop and n["tick"] + n["length"] > start
                 for onset, other in groups.items() if onset != tick for n in other):
            reason = "sustained or adjacent notes"
        else:
            for n in group:
                n["tick"] += delta
            moves.append({"from_tick": tick, "to_tick": tick + delta,
                          "region_s": row["region_s"], "notes": len(group)})
            continue
        held.append({"tick": tick, "reason": reason})
    after = analyse_timing({**data, "notes": notes}, grid)
    return notes, {"before": report, "after": after, "moves": moves, "held": held}


def _verify(path, notes, tempo, length):
    """Decode the exact format-0 subset emitted by composition.render."""
    data = path.read_bytes()
    if (data[:18] != b"MThd\x00\x00\x00\x06\x00\x00\x00\x01\x03\xc0MTrk"
            or int.from_bytes(data[18:22], "big") != len(data) - 22
            or data[22:26] != b"\x00\xff\x51\x03"
            or int.from_bytes(data[26:29], "big") != round(60000000 / tempo)):
        raise ValueError("Unexpected timing MIDI header or tempo")
    pos, tick = 29, 0
    expected = []
    for n in notes:
        expected.append((n["tick"], 144 + n["channel"], n["pitch"], n["velocity"]))
        expected.append((n["tick"] + n["length"], 128 + n["channel"], n["pitch"], 0))
    for event in sorted(expected) + [(length, 255, 47, 0)]:
        delta = 0
        for _ in range(4):
            if pos >= len(data):
                raise ValueError("Truncated MIDI")
            byte = data[pos]
            pos += 1
            delta = delta * 128 + (byte & 127)
            if byte < 128:
                break
        else:
            raise ValueError("Invalid MIDI delta")
        tick += delta
        if (tick, *data[pos:pos + 3]) != event:
            raise ValueError("Timing MIDI differs from plan")
        pos += 3
    if pos != len(data):
        raise ValueError("Extra MIDI data")
    return hashlib.sha256(data).hexdigest()


def region_timing_alternative(working: str, region: int, grid: str = "sixteenth",
                              strength: int = 50) -> dict:
    """Write a separate pair of 960 PPQ note-only MIDI files from a verified saved
    Edit.band region (1-based). Use sixteenth or triplet and 1–100 percent.
    Only isolated high-confidence deviations on one channel qualify. No import.
    """
    if region < 1:
        raise ValueError("Region numbers start at one")
    work = local(working)
    identity = session_identity(str(work))
    data = _read_saved(str(work), False, region)
    notes, details = _plan(data, grid, strength)
    result = {**details, **identity, "region": region, "strength": strength,
              "imported": False, "time_origin": "region start", "ppq": PPQ,
              "length_ticks": data["length"], "notes_only": True}
    if not details["moves"]:
        if identity != session_identity(str(work)):
            raise ValueError("Session changed during timing review")
        return {**result, "status": "no eligible moves"}
    destination = work.parent / ("Timing-" + uuid.uuid4().hex)
    hashes = {}
    with tempfile.TemporaryDirectory(dir=work.parent) as tmp:
        stage = Path(tmp) / "pair"
        stage.mkdir(mode=0o700)
        for name, events in (("Original.mid", data["notes"]), ("Alternative.mid", notes)):
            path = stage / name
            render([dict(n, start=n["tick"], duration=n["length"]) for n in events],
                   path, data["tempo"], ppq=PPQ, end_tick=data["length"])
            hashes[name] = _verify(path, events, data["tempo"], data["length"])
        result.update(status="MIDI pair", sha256=hashes, folder=str(destination))
        (stage / "Timing.json").write_text(json.dumps(result, indent=2))
        if identity != session_identity(str(work)):
            raise ValueError("Session changed during timing preview")
        stage.rename(destination)
    return result
