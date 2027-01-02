"""Move isolated phrases on a separate copy without stretching or truncating audio."""

import shutil
import wave

import numpy as np

from bounce import digest
from pitch_preview import integer_audio, publish_alternative, standalone
from vocal_review import _entries, _track


def _phrases(x, rate):
    # Group activity across short pauses. Require true silence on both channels.
    hop = round(rate * 0.01)
    active = np.flatnonzero(
        np.maximum.reduceat(np.any(x != 0, axis=1), np.arange(0, len(x), hop))
    )
    if not len(active):
        return []
    groups = np.split(active, np.flatnonzero(np.diff(active) > 25) + 1)
    return [(int(g[0]) * hop, min(len(x), (int(g[-1]) + 1) * hop)) for g in groups]


def _locate(phrases, time, rate):
    matches = [(a, b) for a, b in phrases if abs(time - a / rate) <= 0.09]
    if len(matches) != 1:
        return None
    start, end = matches[0]
    return (start, end) if 0.3 * rate <= end - start <= 12 * rate else None


def _detect(x, rate):
    # Recheck voiced starts on the actual shifted samples, using the same frame grid.
    track, _, _ = _track(x.astype(np.float32) / 2**31, rate)
    return _entries(track)


def _move(original, guide, rate, events, checkpoint):
    phrases = _phrases(original, rate)
    targets = _phrases(guide, rate)
    output = original.copy()
    edits = []
    decisions = []
    expected = _detect(original, rate)
    original_entries = expected.copy()
    guide_entries = _detect(guide, rate) * 0.02 + 0.04
    guard = round(0.08 * rate)
    for event in events:
        checkpoint("timing_span")
        offset = event["offset_ms"]
        decision = {**event, "result": "no isolated phrase pair"}
        decisions.append(decision)
        if not 60 <= abs(offset) <= 160:
            decision["result"] = "outside timing limits"
            continue
        segment = _locate(phrases, event["lead_s"], rate)
        target = _locate(targets, event["guide_s"], rate)
        if not segment or not target:
            continue
        a, b = segment
        c, d = target
        if (
            abs((b - a) - (d - c)) > 0.04 * rate
            or abs((a - c) * 1000 / rate - offset) > 30
        ):
            decision["result"] = "phrase boundaries disagree"
            continue
        if (
            min(c, len(guide) - d) < guard
            or np.any(guide[c - guard : c])
            or np.any(guide[d : d + guard])
        ):
            continue
        matching_guide = guide_entries[
            (guide_entries >= c / rate - 0.06) & (guide_entries < d / rate)
        ]
        if (
            len(matching_guide) != 1
            or abs(matching_guide[0] - event["guide_s"]) > 0.001
        ):
            decision["result"] = "ambiguous guide entries"
            continue
        indices = np.flatnonzero(
            (original_entries * 0.02 + 0.04 >= a / rate - 0.06)
            & (original_entries * 0.02 + 0.04 < b / rate)
        )
        if (
            len(indices) != 1
            or abs(original_entries[indices[0]] * 0.02 + 0.04 - event["lead_s"]) > 0.001
        ):
            decision["result"] = "ambiguous lead entries"
            continue
        # Move toward the guide, leaving some of the original phrasing.
        shift_ms = -int(np.sign(offset)) * min(100, round(abs(offset) / 30) * 20)
        shift = round(shift_ms * rate / 1000)
        left = min(a, a + shift)
        right = max(b, b + shift)
        if (
            left < guard
            or right + guard > len(output)
            or np.any(output[left - guard : a])
            or np.any(output[b : right + guard])
            or (edits and left < edits[-1]["end_frame"] + guard)
        ):
            decision["result"] = "insufficient silent margins"
            continue
        output[a:b] = 0
        output[a + shift : b + shift] = original[a:b]
        expected[indices[0]] += shift_ms // 20
        decision["result"] = "shifted for verification"
        edits.append(
            {
                "start_frame": left,
                "end_frame": right,
                "from_frame": a,
                "to_frame": a + shift,
                "frames": b - a,
                "before_ms": offset,
                "after_ms": offset + shift_ms,
            }
        )
    if edits:
        checkpoint("timing_remeasure")
        detected = _detect(output, rate)
        if not np.array_equal(detected, expected):
            return original, [], decisions, "Voiced entry recheck failed"
        for edit in edits:
            a, b, n = edit["from_frame"], edit["to_frame"], edit["frames"]
            if not np.array_equal(original[a : a + n], output[b : b + n]):
                raise ValueError("Moved phrase changed")
    return (
        output,
        edits,
        decisions,
        "No phrase qualified for a safe move" if not edits else None,
    )


def render_timing(folder, paths, review, checkpoint):
    source, guide = paths["vocal"], paths["guide"]
    if review["basis"] != "guide":
        raise ValueError("Timing needs an aligned vocal guide")
    record = {
        "status": "unchanged",
        "applied_to_mix": False,
        "listening_required": True,
        "vocal_sha256": digest(source),
        "guide_sha256": digest(guide),
        "edits": [],
        "decisions": [],
    }
    if not review["entries"]["events"]:
        record["reason"] = "No unambiguous entry offset"
        return record
    with wave.open(str(source)) as f, wave.open(str(guide)) as g:
        rate = f.getframerate()
        if rate != g.getframerate() or f.getnframes() != g.getnframes():
            raise ValueError("Misaligned guide")
        if shutil.disk_usage(folder).free < f.getnframes() * f.getnchannels() * 30:
            record["reason"] = "Insufficient space for timing previews"
            return record
    out, edits, decisions, reason = _move(
        integer_audio(source),
        integer_audio(guide),
        rate,
        review["entries"]["events"],
        checkpoint,
    )
    record.update(edits=edits, decisions=decisions)
    if reason:
        record["reason"] = reason
        return record
    return publish_alternative(folder, "Timing", source, rate, out, record, checkpoint)


def verify_timing(folder, hashes, record):
    root = folder / "Timing"
    if (
        record["vocal_sha256"] != hashes["vocal"]
        or record["guide_sha256"] != hashes["guide"]
        or record["applied_to_mix"] is not False
        or record["listening_required"] is not True
    ):
        raise ValueError("Invalid timing evidence")
    if record["status"] == "unchanged":
        if root.exists() or root.is_symlink() or record["edits"]:
            raise ValueError("Unexpected timing files")
        return
    if record["status"] != "preview" or not record["edits"] or root.resolve() != root:
        raise ValueError("Invalid timing alternative")
    pair = record["previews"]
    if (
        not abs(pair["A"]["lufs"] - pair["B"]["lufs"]) <= 0.2
        or not record["levels"][1]["dbtp"] <= -1
        or not abs(record["levels"][0]["lufs"] - record["levels"][1]["lufs"]) <= 0.5
    ):
        raise ValueError("Invalid timing levels")
    for name, sha in (
        ("Alternative", record["alternative_sha256"]),
        ("A", pair["A"]["sha256"]),
        ("B", pair["B"]["sha256"]),
    ):
        path = root / (name + ".wav")
        if path.is_symlink() or not path.is_file() or digest(path) != sha:
            raise ValueError("Timing audio changed")
    with wave.open(str(root / "Alternative.wav")) as f:
        rate, n = f.getframerate(), f.getnframes()
    previous = 0
    for edit in record["edits"]:
        a, b, size = edit["from_frame"], edit["to_frame"], edit["frames"]
        before, after = edit["before_ms"], edit["after_ms"]
        if (
            rate != record["rate"]
            or not previous <= min(a, b) < max(a, b) <= n - size
            or not 0.3 * rate <= size <= 12 * rate
            or edit["start_frame"] != min(a, b)
            or edit["end_frame"] != max(a, b) + size
            or not 60 <= abs(before) <= 160
            or not 0 < abs(after) < abs(before)
            or before * after < 0
            or not 40 <= abs(after - before) <= 100
            or b - a != round((after - before) * rate / 1000)
        ):
            raise ValueError("Invalid timing decision")
        previous = edit["end_frame"]


def timing_preview(source: str, guide: str) -> dict:
    """Create an optional timing alternative for an isolated lead against an aligned vocal guide. Move only complete phrases surrounded by digital silence. Never stretch, tune or replace either input."""
    return standalone(source, guide, "Timing", render_timing, verify_timing)
