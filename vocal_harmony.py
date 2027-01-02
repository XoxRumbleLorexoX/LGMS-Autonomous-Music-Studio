"""Editable diatonic harmony and a local, synthetic vowel for an isolated lead."""

import itertools
import json
import os
import shutil
import struct
import tempfile
from pathlib import Path

import numpy as np
from scipy.io import wavfile

from bounce import digest
from composition import render, vlq
from engineering import loudness, pcm
from harmonic_map import TRIADS, analyse
from input_copies import snapshot_inputs, verify_inputs
from projects import media
from review import matched_previews
from vendor.svedki.analysis.gbanalyze.tonality import parse_key
from vocal_review import _time, _track


def _notes(x, rate, key, direction, bpm):
    root, mode = key
    scale = (0, 2, 4, 5, 7, 9, 11) if mode == "major" else (0, 2, 3, 5, 7, 8, 10)
    cents, scores, channel = _track(x, rate)
    pitches = 69 + cents / 100
    nearest = np.rint(pitches)
    usable = (scores >= 0.92) & (abs(pitches - nearest) <= 0.38)
    ids = np.where(usable, nearest, -1).astype(int)
    # Bridge only isolated uncertain frames surrounded by the same pitch.
    repair = (ids[1:-1] == -1) & (ids[2:] == ids[:-2])
    ids[1:-1][repair] = ids[2:][repair]
    edges = np.r_[0, np.flatnonzero(np.diff(ids)) + 1, len(ids)]
    ticks = 480_000_000 / round(60_000_000 / bpm)
    notes = []
    for a, b in itertools.pairwise(edges):
        pitch = int(ids[a])
        pc = (pitch - root) % 12
        if pitch < 0 or pc not in scale or not 10 <= b - a <= 1000:
            continue
        i = scale.index(pc) + (2 if direction == "above" else -2)
        target = pitch - pc + scale[i % 7] + 12 * (i // 7)
        if not 40 <= target <= 84:
            continue
        start, end = _time(a), _time(b)
        level = float(
            np.sqrt(
                np.mean(x[round(start * rate) : round(end * rate), channel - 1] ** 2)
            )
        )
        velocity = int(
            np.clip(round(90 + 12 * np.log2(max(level, 1e-6) / 0.1)), 32, 105)
        )
        onset = round(start * ticks)
        notes.append(
            {
                "start": onset,
                "duration": round(end * ticks) - onset,
                "pitch": target,
                "velocity": velocity,
                "channel": 0,
                "lead_pitch": pitch,
                "start_s": start,
                "end_s": end,
                "periodicity": round(float(np.median(scores[a:b])), 4),
            }
        )
    return notes, channel


def _vowel(note, rate):
    """A tapered harmonic source with fixed /ah/ formants and delayed vibrato."""
    n = round(note["end_s"] * rate) - round(note["start_s"] * rate)
    freq = 440 * 2 ** ((note["pitch"] - 69) / 12)
    t = np.arange(n, dtype=np.float32) / rate
    vibrato = np.clip((t - 0.16) / 0.3, 0, 1) * np.sin(2 * np.pi * 5.2 * t)
    phase = np.cumsum(2 * np.pi * freq / rate * (1 + 0.004 * vibrato), dtype=float)
    y = np.zeros(n, dtype=np.float32)
    for k in range(1, min(48, int(4200 / freq)) + 1):
        hz = k * freq
        amp = 0.06 + sum(
            weight * np.exp(-0.5 * ((hz - center) / width) ** 2)
            for center, width, weight in (
                (760, 110, 1),
                (1180, 140, 0.7),
                (2650, 220, 0.28),
            )
        )
        y += (amp / k**0.8) * np.sin(k * phase)
    env = np.minimum(1, np.minimum(t / 0.045, (n - 1 - np.arange(n)) / rate / 0.075))
    return (
        y
        * (0.5 - 0.5 * np.cos(np.pi * env))
        * (note["velocity"] / 105)
        / np.max(np.abs(y))
    )


def _check_midi(path, notes, bpm):
    data = path.read_bytes()
    if (
        data[:18] != b"MThd" + struct.pack(">IHHH", 6, 0, 1, 480) + b"MTrk"
        or int.from_bytes(data[18:22], "big") != len(data) - 22
    ):
        raise ValueError("Invalid harmony MIDI header")
    track = bytearray(b"\x00\xff\x51\x03" + round(60000000 / bpm).to_bytes(3, "big"))
    last = 0
    for note in notes:
        track += vlq(note["start"] - last) + bytes(
            (144, note["pitch"], note["velocity"])
        )
        track += vlq(note["duration"]) + bytes((128, note["pitch"], 0))
        last = note["start"] + note["duration"]
    if data[22:] != track + b"\x00\xff\x2f\x00":
        raise ValueError("Harmony MIDI differs from planned events")


def _write(path, rate, x):
    if not np.all(np.isfinite(x)) or np.max(np.abs(x)) > 0.99:
        raise ValueError("Invalid guide levels")
    samples = np.rint(x * 2**30).astype(np.int32) * 2
    with path.open("xb") as stream:
        wavfile.write(stream, rate, samples)
    sr, readback = wavfile.read(path, mmap=True)
    if sr != rate or not np.array_equal(readback.reshape(x.shape), samples):
        raise ValueError("Guide readback failed")


def vocal_harmony_preview(
    source: str, key: str, bpm: float, direction: str = "below", backing: str = ""
) -> dict:
    """Create an editable MIDI third and synthetic ah guide from a local isolated lead WAV. Supply the known major or natural minor key, fixed BPM and above or below. Optional aligned backing WAV informs chord filtering and is heard in both versions. A is the original balance, B adds the guide. Never modifies the session or imitates the singer."""
    return _render(source, key, bpm, direction, backing)


def harmony_request(vocal, options):
    if options is None:
        return None
    if (
        not vocal
        or not isinstance(options, dict)
        or set(options) - {"key", "bpm", "direction"}
    ):
        raise ValueError(
            "Harmony needs an isolated vocal, key, bpm and optional direction"
        )
    key = options.get("key")
    bpm = options.get("bpm")
    direction = options.get("direction", "below")
    if (
        not isinstance(key, str)
        or len(key) > 40
        or not parse_key(key)
        or type(bpm) not in (float, int)
        or not 20 <= bpm <= 300
        or direction not in ("above", "below")
    ):
        raise ValueError(
            "Choose a major/minor key, fixed bpm 20–300 and above or below"
        )
    return {"key": key.strip(), "bpm": float(bpm), "direction": direction}


def _render(
    source, key, bpm, direction, backing, *, stage=None, checkpoint=lambda _: None
):
    parsed = parse_key(key)
    if parsed is None or direction not in ("above", "below") or not 20 <= bpm <= 300:
        raise ValueError("Choose a major/minor key, above or below and 20–300 BPM")
    src = media(source)
    if src.suffix.lower() != ".wav" or not src.is_file():
        raise ValueError("Use a standalone isolated vocal PCM WAV")
    sha = digest(src)
    rate, x = pcm(src)
    if rate < 16000 or len(x) < rate or x.size > 32_000_000:
        raise ValueError(
            "Use at least one second at 16 kHz or higher, up to 32 million channel samples"
        )
    notes, channel = _notes(x, rate, parsed, direction, bpm)
    inputs = {"source": src}
    hashes = {"source": sha}
    chords = []
    rejected = []
    if backing:
        bed_path = media(backing)
        if bed_path.suffix.lower() != ".wav" or bed_path.samefile(src):
            raise ValueError("Use a distinct aligned backing WAV")
        inputs = {"source": bed_path, "vocal": src}
        hashes = {"source": digest(bed_path), "vocal": sha}
        sr, bed = pcm(bed_path)
        if sr != rate or len(bed) != len(x) or bed.size > 32_000_000:
            raise ValueError(
                "Align backing frame count and sample rate within the size limit"
            )
        chords = analyse(bed, rate, "backing", key)["triads"]
        classes = dict(TRIADS)
        keep = []
        for note in notes:
            conflicts = [
                c["chord"]
                for c in chords
                if min(note["end_s"], c["end_s"]) - max(note["start_s"], c["start_s"])
                >= 0.1
                and note["pitch"] % 12 not in classes[c["chord"]]
            ]
            if conflicts:
                rejected.append({**note, "possible_conflicts": conflicts})
            else:
                keep.append(note)
        notes = keep
    if any(digest(path) != hashes[role] for role, path in inputs.items()):
        raise ValueError("Input changed during analysis")
    info = {
        "source_sha256": sha,
        "input_backups": hashes if notes else {},
        "backing_included": bool(backing),
        "triads_detected": len(chords),
        "conflicts_skipped": len(rejected),
        "key": key,
        "bpm": bpm,
        "direction": direction,
        "channel": channel,
        "note_count": len(notes),
        "synthetic_guide": True,
        "listening_required": True,
        "applied_to_mix": False,
        "release_approved": False,
    }
    if not notes:
        reason = (
            "All proposed notes conflict with estimated backing triads"
            if rejected
            else "No stable in-key notes in range"
        )
        return dict(info, status="skipped", reason=reason)
    size = max(x.size, bed.size) if backing else x.size
    if shutil.disk_usage(src.parent).free < size * 40 + sum(
        p.stat().st_size for p in inputs.values()
    ):
        raise ValueError("Insufficient space for harmony previews")
    if stage is None:
        folder = Path(tempfile.mkdtemp(prefix="LGMS-Harmony-", dir=src.parent))
        backup = snapshot_inputs(folder, inputs, hashes)["source"]
    else:
        folder = stage
        backup = inputs["source"]
    checkpoint("harmony_synthesis")
    midi = folder / "Harmony.mid"
    render(notes, midi, bpm)
    _check_midi(midi, notes, bpm)
    guide = np.zeros(len(x), dtype=np.float32)
    for note in notes:
        left, right = round(note["start_s"] * rate), round(note["end_s"] * rate)
        guide[left:right] = _vowel(note, rate)
    active = guide != 0
    level = np.sqrt(np.mean(x[active, channel - 1] ** 2))
    guide *= min(0.32, 0.25 * level / np.sqrt(np.mean(guide[active] ** 2)))
    if backing:
        x = x + bed
        del bed
    mix = x + guide[:, None]
    peak = max(float(np.max(abs(mix))), float(np.max(abs(x))))
    trim = 0.95 / max(0.95, peak)
    if backing:
        backup = folder / "Balance.wav"
        _write(backup, rate, x * trim)
    mix *= trim
    stem, layered = folder / "Guide.wav", folder / "Layered.wav"
    _write(stem, rate, guide)
    _write(layered, rate, mix)
    meters = [loudness(str(p)) for p in (backup, layered)]
    previews = matched_previews(
        folder, backup, layered, meters, lambda label: checkpoint("harmony_" + label)
    )
    if stage is None:
        verify_inputs(folder / "Inputs", hashes)
    if any(digest(path) != hashes[role] for role, path in inputs.items()):
        raise ValueError("Original input changed during rendering")
    files = [midi, stem, layered]
    if backing:
        files.append(backup)
    result = dict(
        info,
        status="preview",
        folder=str(folder),
        midi=str(midi),
        guide=str(stem),
        layered=str(layered),
        mix_gain=trim,
        previews=previews,
        sha256={p.name: digest(p) for p in files},
    )
    if stage is not None:
        for field in ("folder", "midi", "layered", "guide"):
            del result[field]
    with (folder / "Harmony.json").open("x") as stream:
        json.dump(
            dict(result, notes=notes, triads=chords, rejected=rejected),
            stream,
            indent=2,
            allow_nan=False,
        )
    return result


ARTIFACTS = ("Harmony.mid", "Guide.wav", "Balance.wav", "Layered.wav")
SKIPS = {
    "No measurable programme loudness",
    "Unverified preview levels",
    "Preview loudness mismatch",
    "Insufficient space for harmony previews",
}


def render_delivery(folder, report, checkpoint):
    checkpoint("vocal_harmony")
    copies = verify_inputs(folder / "Inputs", report["input_backups"])
    request = report["harmony_requested"]
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        stage = Path(tmp)
        try:
            result = _render(
                copies["vocal"],
                backing=copies["source"],
                stage=stage,
                checkpoint=checkpoint,
                **request,
            )
        except ValueError as exc:
            if str(exc) not in SKIPS:
                raise
            return {
                **request,
                "status": "skipped",
                "reason": str(exc),
                "applied_to_mix": False,
                "release_approved": False,
            }
        if result["status"] == "preview":
            out = folder / "Harmony"
            out.mkdir(mode=0o700)
            for name in (*ARTIFACTS, "A.wav", "B.wav", "Harmony.json"):
                os.link(stage / name, out / name)
            result["record_sha256"] = digest(out / "Harmony.json")
    return result


def delivery_files(report):
    request = report.get("harmony_requested")
    item = report.get("harmony_preview")
    if request is None and item is None:
        return {}
    inputs = report["input_backups"]
    if (
        not request
        or harmony_request("vocal" in inputs, request) != request
        or not item
        or any(item.get(k) != v for k, v in request.items())
        or item.get("applied_to_mix") is not False
        or item.get("release_approved") is not False
    ):
        raise ValueError("Harmony request or decision changed")
    if item["status"] == "skipped" and item.get("reason"):
        return {}
    if (
        item["status"] != "preview"
        or item["input_backups"] != {k: inputs[k] for k in ("source", "vocal")}
        or item["source_sha256"] != inputs["vocal"]
        or item["synthetic_guide"] is not True
        or not item["backing_included"]
        or item["note_count"] < 1
        or set(item["sha256"]) != set(ARTIFACTS)
    ):
        raise ValueError("Invalid harmony delivery")
    pair = item["previews"]
    if not abs(pair["A"]["lufs"] - pair["B"]["lufs"]) <= 0.2:
        raise ValueError("Harmony previews are not matched")
    files = {"Harmony/" + name: item["sha256"][name] for name in ARTIFACTS}
    files["Harmony/Harmony.json"] = item["record_sha256"]
    for label in "AB":
        files["Harmony/" + label + ".wav"] = pair[label]["sha256"]
    return files
