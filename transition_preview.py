"""Optional, linked-channel attenuation at measured level steps on verified PCM copies."""

import json
import shutil
import tempfile
from pathlib import Path

import numpy as np
from scipy.io import wavfile

from bounce import digest
from engineering import db
from input_copies import snapshot_inputs, verify_inputs
from pitch_preview import integer_audio, publish_alternative
from projects import media
from reference_pair import geometry
from repetition import soften_first
from structure import transition_map


def eligible(record):
    return [
        e
        for e in record["transitions"]
        if e["level_cue"]
        and e["band_shift"] <= 0.20
        and 5 <= abs(e["level_change_db"]) <= 16
    ]


def _rms(x):
    return db(np.sqrt(np.mean(np.square(x, dtype=np.float64))) / 2**31)


def _step(x, rate, event):
    centre = round(event["at_s"] * rate)
    # Half-second RMS boundaries may land on either side of the true step.
    # Compare adjacent 50 ms windows at 1 ms spacing using a local energy sum.
    w = round(rate * 0.05)
    cuts = centre + np.rint(np.arange(-500, 501) * rate / 1000).astype(int)
    cuts = cuts[(cuts >= 10 * w) & (cuts + 10 * w <= len(x))]
    if not cuts.size:
        return None
    start = cuts[0] - w
    region = x[start : cuts[-1] + w]
    power = np.square(region, dtype=np.float64).sum(axis=1)
    energy = np.r_[0.0, np.cumsum(power)]
    idx = cuts - start
    before = np.maximum(1.0, energy[idx] - energy[idx - w])
    after = np.maximum(1.0, energy[idx + w] - energy[idx])
    edges = np.sign(event["level_change_db"]) * 10 * np.log10(after / before)
    if max(edges) < 4:
        return None
    cut = int(cuts[np.argmax(edges)])
    blocks = x[cut - 10 * w : cut + 10 * w].reshape(20, -1)
    levels = np.array([_rms(b) for b in blocks])
    if min(levels) < -60 or max(np.ptp(levels[:10]), np.ptp(levels[10:])) > 2:
        return None
    delta = _rms(x[cut : cut + 2 * w]) - _rms(x[cut - 2 * w : cut])
    if abs(delta - event["level_change_db"]) > 2 or not 5 <= abs(delta) <= 16:
        return None
    # Fade into the attenuation just before the louder edge and out over 600 ms.
    short, long = round(rate * 0.02), round(rate * 0.6)
    left, right = (short, long) if delta > 0 else (long, short)
    start, end = cut - left, cut + right
    if start < 0 or end > len(x):
        return None
    phase = np.r_[
        np.linspace(0, np.pi, left, endpoint=False), np.linspace(np.pi, 0, right)
    ]
    gain = 10 ** (-(1 - np.cos(phase)) / 20)
    adjusted = np.rint(x[start:end] * gain[:, None]).astype(np.int32)
    probe = x[cut - 2 * w : cut + 2 * w].copy()
    lo = max(start, cut - 2 * w)
    hi = min(end, cut + 2 * w)
    probe[lo - cut + 2 * w : hi - cut + 2 * w] = adjusted[lo - start : hi - start]
    measured = _rms(probe[2 * w :]) - _rms(probe[: 2 * w])
    if delta * measured <= 0 or abs(delta) - abs(measured) < 1:
        return None
    return adjusted, {
        "at_s": round(cut / rate, 4),
        "cut_frame": cut,
        "start_frame": start,
        "end_frame": end,
        "before_db": round(delta, 2),
        "after_db": round(measured, 2),
        "maximum_cut_db": 2,
    }


def _apply(x, rate, record):
    edits = []
    for event in eligible(record):
        result = _step(x, rate, event)
        if result is None:
            continue
        adjusted, edit = result
        if edits and edits[-1]["end_frame"] > edit["start_frame"]:
            continue
        x[edit["start_frame"] : edit["end_frame"]] = adjusted
        edits.append(edit)
    return edits or soften_first(x, rate, record)


def render_transition(folder, record, checkpoint):
    src = folder / "Inputs/source.wav"
    info = geometry(src)
    evidence = {
        "source_sha256": digest(src),
        "status": "unchanged",
        "track": record["track"],
        "edits": [],
        "applied_to_mix": False,
        "listening_required": True,
    }
    if not eligible(record) and not any(
        m["return_change_db"] <= -2.5 for m in record.get("repeated_passages", [])
    ):
        return {
            **evidence,
            "reason": "No qualifying level step or quieter repeated passage",
        }
    if shutil.disk_usage(folder).free < info["frames"] * info["channels"] * 24:
        return {**evidence, "reason": "Insufficient space for transition previews"}
    checkpoint("transition_automation")
    x = integer_audio(src)
    edits = _apply(x, info["rate"], record)
    if not edits:
        return {
            **evidence,
            "reason": "No step or repeat adjustment passed local checks",
        }
    evidence["edits"] = edits
    return publish_alternative(
        folder, "Transition", src, info["rate"], x, evidence, checkpoint
    )


def verify_transition(folder, expected, record, item):
    root = folder / "Transition"
    src = folder / "Inputs/source.wav"
    if (
        not item
        or item["track"] != record["track"]
        or item["source_sha256"] != expected
        or item["applied_to_mix"] is not False
        or item["listening_required"] is not True
    ):
        raise ValueError("Invalid transition evidence")
    if item["status"] == "unchanged":
        if root.exists() or root.is_symlink() or item["edits"] or not item["reason"]:
            raise ValueError("Invalid transition bypass")
        return
    spec = geometry(src)
    if item["status"] != "preview" or not item["edits"] or item["rate"] != spec["rate"]:
        raise ValueError("Invalid transition alternative")
    pair = item["previews"]
    a, b = item["levels"]
    if (
        not abs(a["lufs"] - b["lufs"]) <= 0.5
        or not b["dbtp"] <= -1
        or not abs(pair["A"]["lufs"] - pair["B"]["lufs"]) <= 0.2
    ):
        raise ValueError("Unsafe transition preview levels")
    for name, sha in (
        ("Alternative", item["alternative_sha256"]),
        ("A", pair["A"]["sha256"]),
        ("B", pair["B"]["sha256"]),
    ):
        path = root / (name + ".wav")
        if (
            path.resolve() != path
            or not path.is_file()
            or digest(path) != sha
            or geometry(path) != spec
        ):
            raise ValueError("Transition preview changed")
    x = integer_audio(src)
    edits = _apply(x, spec["rate"], record)
    _, actual = wavfile.read(root / "Alternative.wav", mmap=True)
    if (
        actual.dtype != np.int32
        or edits != item["edits"]
        or not np.array_equal(x, actual.reshape(x.shape))
    ):
        raise ValueError("Transition edit replay failed")


def transition_preview(source: str) -> dict:
    """Audition stereo-linked cuts at stable steps or soften an earlier passage when a close repeat is quieter. Never changes the mix. Verify the musical effect by ear."""
    src = media(source)
    record = transition_map(str(src))
    hashes = {"source": record["source_sha256"]}
    folder = Path(tempfile.mkdtemp(prefix="LGMS-Transition-", dir=src.parent))
    snapshot_inputs(folder, {"source": src}, hashes)
    item = render_transition(folder, record, lambda stage: None)
    verify_inputs(folder / "Inputs", hashes)
    verify_transition(folder, hashes["source"], record, item)
    if digest(src) != hashes["source"]:
        raise ValueError("Source changed during transition preview")
    with (folder / "Transition.json").open("x") as stream:
        json.dump(item, stream, indent=2, allow_nan=False)
    return {"folder": str(folder), **item}
