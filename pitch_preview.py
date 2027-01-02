"""Conservative offline pitch alternatives. Never apply them to the main mix."""

import json
import shutil
import tempfile
from pathlib import Path

import numpy as np
from scipy.io import wavfile
from scipy.ndimage import map_coordinates

from bounce import digest
from engineering import loudness, pcm
from input_copies import snapshot_inputs, verify_inputs
from projects import media
from review import matched_previews
from vocal_review import _track, vocal_review


def _shift(x, rate, hz, offset):
    """Blend neighbouring pitch periods at the same phase on both channels.

    Integrate a smooth rate change and finish on a whole cycle so neither edge
    needs a splice or a time shift. A failed check always leaves the input alone.
    """
    n = len(x)
    t = np.arange(n, dtype=float)
    fade = round(rate * 0.08)
    shape = np.ones(n)
    shape[:fade] = np.sin(np.linspace(0, np.pi / 2, fade)) ** 2
    shape[-fade:] = shape[:fade][::-1]
    cycles = np.cumsum(shape * hz / rate)
    # Request two thirds of the difference, bounded to 35 cents.
    ratio = 2 ** (np.clip(-offset * 2 / 3, -35, 35) / 1200)
    count = round(float(cycles[-1] * (ratio - 1)))
    if not count or abs(1200 * np.log2(1 + count / cycles[-1])) > 40:
        return None
    phase = np.mod(cycles * (count / cycles[-1]), 1)
    weight = np.sin(np.pi * phase / 2) ** 2
    position = np.cumsum(hz / rate)
    ahead = np.interp(position + phase, position, t)
    behind = np.interp(position + phase - 1, position, t)
    result = np.empty_like(x)
    for i in range(x.shape[1]):
        a = map_coordinates(x[:, i], [ahead], mode="nearest", order=3)
        b = map_coordinates(x[:, i], [behind], mode="nearest", order=3)
        result[:, i] = (1 - weight) * a + weight * b
    result[[0, -1]] = x[[0, -1]]
    return result


def _stable(x, rate):
    pitch, score, _ = _track(x, rate)
    if not np.isfinite(pitch).all() or np.min(score) < 0.93 or np.ptp(pitch) > 28:
        return None
    return pitch


def _check_signal(before, after, rate):
    if not np.isfinite(after).all() or np.max(abs(after)) >= 0.99:
        return False
    if (
        np.max(abs(np.diff(after, axis=0)))
        > 1.4 * np.max(abs(np.diff(before, axis=0))) + 1e-5
    ):
        return False
    hop = round(rate * 0.04)

    def levels(x):
        starts = np.arange(0, len(x), hop)
        if len(x) - starts[-1] < hop / 2:
            starts = starts[:-1]
        power = np.add.reduceat(np.square(x, dtype=float), starts, axis=0)
        return 10 * np.log10(
            np.maximum(power / np.diff(np.r_[starts, len(x)])[:, None], 1e-12)
        )

    a, b = levels(before), levels(after)
    return not np.any((np.maximum(a, b) > -60) & (abs(a - b) > 1))


def _try(x, y, rate):
    a, b = _stable(x, rate), _stable(y, rate)
    if a is None or b is None:
        return None
    offset = float(np.median(a - b))
    if not 25 <= abs(offset) <= 60:
        return None
    axis = 0.04 + np.arange(len(a)) * 0.02
    hz = 440 * 2 ** (np.interp(np.arange(len(x)) / rate, axis, a) / 1200)
    changed = _shift(x, rate, hz, offset)
    if changed is None or not _check_signal(x, changed, rate):
        return None
    # Measure the middle of the phrase independently of the edge ramps.
    cut = round(rate * 0.12)
    core = slice(cut, -cut)
    after = _stable(changed[core], rate)
    target = _stable(y[core], rate)
    original = _stable(x[core], rate)
    if any(z is None for z in (after, target, original)):
        return None
    prior = float(np.median(original - target))
    residual = float(np.median(after - target))
    if (
        abs(residual) > abs(prior) - 8
        or abs(residual) > 24
        or abs(prior - residual) > 41
        or prior * residual < 0
    ):
        return None
    return changed, {"before_cents": round(prior, 2), "after_cents": round(residual, 2)}


def render_pitch(folder, paths, review, checkpoint):
    source, guide = paths["vocal"], paths["guide"]
    evidence = {
        "status": "unchanged",
        "applied_to_mix": False,
        "listening_required": True,
        "vocal_sha256": digest(source),
        "guide_sha256": digest(guide),
        "edits": [],
        "decisions": [],
    }
    events = review["pitch"]["events"]
    if review["basis"] != "guide":
        raise ValueError("An isolated guide is required")
    if not events:
        evidence["reason"] = "No sustained guide offset"
        return evidence
    rate, voice = pcm(source)
    other, example = pcm(guide)
    if rate != other or len(voice) != len(example):
        raise ValueError("Guide must match sample rate and length")
    attempts = 0
    for event in events:
        decision = {
            "start_s": event["start_s"],
            "end_s": event["end_s"],
            "offset_cents": event["offset_cents"],
        }
        evidence["decisions"].append(decision)
        if not 25 <= abs(event["offset_cents"]) <= 60 or event["periodicity"] < 0.95:
            decision["result"] = "outside offset or periodicity limits"
            continue
        start = round((event["start_s"] + 0.08) * rate)
        end = round((event["end_s"] - 0.08) * rate)
        if not 0.6 * rate <= end - start <= min(12 * rate, 800000):
            decision["result"] = "outside duration limits"
            continue
        checkpoint("pitch_span")
        segment = slice(start, end)
        outcome = _try(voice[segment], example[segment], rate)
        if outcome is None:
            decision["result"] = "failed stability or signal checks"
            attempts += 1
            if attempts == 2:
                evidence["stop_reason"] = "two consecutive unsuccessful spans"
                break
            continue
        attempts = 0
        decision["result"] = "passed local checks"
        voice[segment], metrics = outcome
        evidence["edits"].append(dict(start_frame=start, end_frame=end, **metrics))
    if not evidence["edits"]:
        evidence["reason"] = "No span passed pitch, stability and signal checks"
        return evidence
    checkpoint("pitch_verify")
    if shutil.disk_usage(folder).free < voice.size * 30:
        raise ValueError("Insufficient disk space for pitch previews")
    out = integer_audio(source)
    for edit in evidence["edits"]:
        section = slice(edit["start_frame"], edit["end_frame"])
        out[section] = np.rint(voice[section] * 2147483648).astype(np.int32)
    del voice, example
    return publish_alternative(folder, "Pitch", source, rate, out, evidence, checkpoint)


def integer_audio(source):
    # Preserve untouched samples exactly, including low bits in 32-bit originals.
    _, raw = wavfile.read(source)
    integers = raw.reshape(len(raw), -1)
    if raw.dtype == np.uint8:
        out = (integers.astype(np.int32) - 128) << 24
    else:
        out = integers.astype(np.int32) << (32 - 8 * raw.dtype.itemsize)
    return out


def publish_alternative(folder, name, source, rate, out, evidence, checkpoint):
    root = folder / name
    with tempfile.TemporaryDirectory(dir=folder) as temp:
        stage = Path(temp)
        alt = stage / "Alternative.wav"
        with alt.open("xb") as stream:
            wavfile.write(stream, rate, out)
        sr, decoded = wavfile.read(alt, mmap=True)
        if sr != rate or not np.array_equal(decoded.reshape(out.shape), out):
            raise ValueError(name + " alternative readback failed")
        del decoded, out
        try:
            meters = [loudness(str(p)) for p in (source, alt)]
        except ValueError as exc:
            if str(exc) != "No measurable programme loudness":
                raise
            evidence.update(edits=[], reason="No measurable programme loudness")
            return evidence
        if meters[1]["dbtp"] > -1 or abs(meters[0]["lufs"] - meters[1]["lufs"]) > 0.5:
            evidence.update(
                edits=[], reason="Alternative failed peak or integrated level check"
            )
            return evidence
        try:
            previews = matched_previews(
                stage, source, alt, meters, lambda s: checkpoint(name.lower() + "_" + s)
            )
        except ValueError as exc:
            if str(exc) not in (
                "Unverified preview levels",
                "Preview loudness mismatch",
                "No measurable programme loudness",
            ):
                raise
            evidence.update(
                edits=[],
                reason="Could not verify " + name.lower() + " preview loudness",
            )
            return evidence
        evidence.update(
            status="preview",
            rate=rate,
            previews=previews,
            levels=meters,
            alternative_sha256=digest(alt),
        )
        root.mkdir(mode=0o700)
        for filename in ("Alternative.wav", "A.wav", "B.wav"):
            (stage / filename).rename(root / filename)
    return evidence


def verify_pitch(folder, hashes, evidence):
    root = folder / "Pitch"
    if (
        evidence["vocal_sha256"] != hashes["vocal"]
        or evidence["guide_sha256"] != hashes["guide"]
        or evidence["applied_to_mix"] is not False
        or evidence["listening_required"] is not True
    ):
        raise ValueError("Invalid pitch evidence")
    if evidence["status"] == "unchanged":
        if root.exists() or root.is_symlink() or evidence["edits"]:
            raise ValueError("Unexpected pitch alternative")
        return
    if (
        evidence["status"] != "preview"
        or root.resolve() != root
        or not evidence["edits"]
    ):
        raise ValueError("Invalid pitch alternative")
    previous = 0
    for edit in evidence["edits"]:
        before, after = edit["before_cents"], edit["after_cents"]
        if (
            not previous <= edit["start_frame"] < edit["end_frame"]
            or not 8 - 0.02 <= abs(before) - abs(after) <= 41.02
            or not abs(after) <= 24
            or before * after < 0
        ):
            raise ValueError("Invalid pitch decision")
        previous = edit["end_frame"]
    if (
        not 16000 <= evidence["rate"] <= 192000
        or not evidence["levels"][1]["dbtp"] <= -1
        or not abs(evidence["levels"][0]["lufs"] - evidence["levels"][1]["lufs"]) <= 0.5
    ):
        raise ValueError("Pitch levels outside limits")
    pair = evidence["previews"]
    if not abs(pair["A"]["lufs"] - pair["B"]["lufs"]) <= 0.2:
        raise ValueError("Unmatched pitch previews")
    for name, sha in (
        ("Alternative", evidence["alternative_sha256"]),
        ("A", pair["A"]["sha256"]),
        ("B", pair["B"]["sha256"]),
    ):
        path = root / (name + ".wav")
        if path.is_symlink() or not path.is_file() or digest(path) != sha:
            raise ValueError("Pitch preview changed")


def pitch_preview(source: str, guide: str) -> dict:
    """Try small pitch corrections on a copy of an isolated lead against an aligned guide. No timing edits. Compare Pitch/A.wav and B.wav before using Alternative.wav."""
    return standalone(source, guide, "Pitch", render_pitch, verify_pitch)


def standalone(source, guide, name, render, verify):
    a, b = media(source), media(guide)
    review = vocal_review(str(a), str(b))
    hashes = dict(zip(("vocal", "guide"), review["input_sha256"], strict=True))
    folder = Path(tempfile.mkdtemp(prefix="LGMS-" + name + "-", dir=a.parent))
    copies = snapshot_inputs(
        folder,
        {"source": a, "guide": b},
        {"source": hashes["vocal"], "guide": hashes["guide"]},
    )
    record = render(
        folder,
        {"vocal": copies["source"], "guide": copies["guide"]},
        review,
        lambda stage: None,
    )
    verify_inputs(
        folder / "Inputs", {"source": hashes["vocal"], "guide": hashes["guide"]}
    )
    if [digest(a), digest(b)] != review["input_sha256"]:
        raise ValueError(name + " input changed")
    verify(folder, hashes, record)
    with (folder / (name + ".json")).open("x") as f:
        json.dump(record, f, indent=2, allow_nan=False)
    return {"folder": str(folder), **record}
