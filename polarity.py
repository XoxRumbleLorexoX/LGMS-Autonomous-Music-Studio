"""Audition a possible wiring inversion. Never infer intent or replace a mix."""

import json
import shutil
import tempfile
from pathlib import Path

import numpy as np
from scipy.io import wavfile

from alignment import _info, _measure
from bounce import digest
from engineering import db
from input_copies import snapshot_inputs, verify_inputs
from pitch_preview import integer_audio, publish_alternative
from projects import media
from reference_pair import geometry


def flagged(diagnosis):
    return sorted(
        {
            "vocal" if e["track"] == "lead" else "source"
            for e in diagnosis["findings"]
            if e["issue"] == "mono_loss"
        }
    )


def _assessment(x, rate):
    if x.shape[1] != 2 or len(x) < 2 * rate:
        return None, "Need at least two seconds of stereo audio"
    if np.any(x[:, 1] == np.iinfo(np.int32).min):
        return None, "Right channel contains an unrepresentable inverted sample"
    active = 0
    worst = -1.0
    before = after = total = 0.0
    width = rate // 4
    starts = list(range(0, len(x), width))
    # Include very short tails in the last window so a single sample cannot
    # create a spurious zero-variance channel.
    if len(x) - starts[-1] < rate // 20:
        starts.pop()
    for start, end in zip(starts, starts[1:] + [len(x)], strict=True):
        block = x[start:end].astype(float) / 2**31
        a, b = block.T
        full = float(np.sum(block**2) / 2)
        old = float(np.sum(((a + b) / 2) ** 2))
        new = float(np.sum(((a - b) / 2) ** 2))
        total += full
        before += old
        after += new
        if full < len(block) * 1e-6:
            continue
        centred = block - block.mean(axis=0)
        left, right = centred.T
        scale = float(np.sqrt(np.sum(left**2) * np.sum(right**2)))
        if scale <= 1e-15:
            return None, "Insufficient activity in both channels"
        correlation = float(np.sum(left * right) / scale)
        if correlation > -0.95 or old > full * 0.1 or new < full * 0.9:
            return None, "Inversion is not consistent throughout the active audio"
        active += len(block)
        worst = max(worst, correlation)
    if active < 2 * rate:
        return None, "Too little active stereo evidence"
    decision, windows = _measure(x[:, :1], x[:, 1:], rate)
    if decision != (0, -1) or any(
        w["distinct"] and (w["lag_samples"] or w["polarity"] != -1) for w in windows
    ):
        return None, "Ambiguous waveform or a possible interchannel delay"
    if before > total * 0.1 or after < total * 0.9:
        return None, "Insufficient full-track mono improvement"
    return {
        "inverted_channel": 2,
        "active_frames": active,
        "least_negative_correlation": round(worst, 6),
        "zero_lag_windows": sum(w["distinct"] for w in windows),
        "original_mono_db": round(db(np.sqrt(before / total)), 2) if before else None,
        "alternative_mono_db": round(db(np.sqrt(after / total)), 2),
    }, None


def _fold(x, sign):
    # Fixed half gain on both mono checks. Never normalise near-cancellation.
    return np.rint(
        (x[:, 0].astype(np.int64) + sign * x[:, 1].astype(np.int64)) / 4
    ).astype(np.int32)


def render_polarity(folder, role, checkpoint):
    source = folder / "Inputs" / (role + ".wav")
    info = geometry(source)
    evidence = {
        "status": "unchanged",
        "source_sha256": digest(source),
        "edits": [],
        "applied_to_mix": False,
        "listening_required": True,
    }
    if shutil.disk_usage(folder).free < info["frames"] * 64:
        return {**evidence, "reason": "Insufficient space for polarity previews"}
    checkpoint("polarity_" + role)
    data = integer_audio(source)
    edit, reason = _assessment(data, info["rate"])
    if not edit:
        return {**evidence, "reason": reason}
    name = "Polarity-" + role
    evidence["edits"] = [edit]
    data[:, 1] *= -1
    result = publish_alternative(
        folder, name, source, info["rate"], data, evidence, checkpoint
    )
    if result["status"] == "preview":
        result["mono"] = {}
        for label, sign in (("MonoA", -1), ("MonoB", 1)):
            path = folder / name / (label + ".wav")
            with path.open("xb") as stream:
                wavfile.write(stream, info["rate"], _fold(data, sign))
            result["mono"][label] = digest(path)
    return result


def verify_polarity(folder, hashes, roles, results):
    if set(results) != set(roles):
        raise ValueError("Missing or unexpected polarity decision")
    for role in roles:
        item = results[role]
        root = folder / ("Polarity-" + role)
        if (
            role not in ("source", "vocal")
            or item["source_sha256"] != hashes[role]
            or item["applied_to_mix"] is not False
            or item["listening_required"] is not True
        ):
            raise ValueError("Invalid polarity evidence")
        if item["status"] == "unchanged":
            if (
                item["edits"]
                or root.is_symlink()
                or root.exists()
                or not item["reason"]
            ):
                raise ValueError("Invalid polarity bypass")
            continue
        source = folder / "Inputs" / (role + ".wav")
        spec = geometry(source)
        if item["status"] != "preview" or item["rate"] != spec["rate"]:
            raise ValueError("Invalid polarity preview")
        pair = item["previews"]
        a, b = item["levels"]
        if (
            not abs(a["lufs"] - b["lufs"]) <= 0.5
            or not b["dbtp"] <= -1
            or not abs(pair["A"]["lufs"] - pair["B"]["lufs"]) <= 0.2
        ):
            raise ValueError("Unsafe polarity preview levels")
        data = integer_audio(source)
        edit, _ = _assessment(data, spec["rate"])
        if not edit or [edit] != item["edits"]:
            raise ValueError("Polarity evidence changed")
        for label, sha in (
            ("Alternative", item["alternative_sha256"]),
            ("A", pair["A"]["sha256"]),
            ("B", pair["B"]["sha256"]),
            ("MonoA", item["mono"]["MonoA"]),
            ("MonoB", item["mono"]["MonoB"]),
        ):
            path = root / (label + ".wav")
            expected = {**spec, "channels": 1} if label.startswith("Mono") else spec
            if (
                path.resolve() != path
                or not path.is_file()
                or digest(path) != sha
                or geometry(path) != expected
            ):
                raise ValueError("Polarity audio changed")
            if label in ("A", "B"):
                continue
            _, samples = wavfile.read(path, mmap=True)
            if label == "Alternative":
                correct = np.array_equal(samples[:, 0], data[:, 0]) and np.array_equal(
                    samples[:, 1], -data[:, 1]
                )
            else:
                correct = np.array_equal(
                    samples, _fold(data, 1 if label == "MonoA" else -1)
                )
            if samples.dtype != np.int32 or not correct:
                raise ValueError("Polarity replay failed")


def polarity_preview(source: str) -> dict:
    """Check a stereo WAV for consistent zero-delay channel inversion. Audition a separate copy, matched stereo previews and equal-gain mono checks. Never applies the edit."""
    src = media(source)
    _info(src)
    hashes = {"source": digest(src)}
    folder = Path(tempfile.mkdtemp(prefix="LGMS-Polarity-", dir=src.parent))
    snapshot_inputs(folder, {"source": src}, hashes)
    result = render_polarity(folder, "source", lambda stage: None)
    verify_inputs(folder / "Inputs", hashes)
    verify_polarity(folder, hashes, ["source"], {"source": result})
    if digest(src) != hashes["source"]:
        raise ValueError("Original changed during polarity preview")
    with (folder / "Polarity.json").open("x") as f:
        json.dump(result, f, indent=2, allow_nan=False)
    return {"folder": str(folder), **result}
