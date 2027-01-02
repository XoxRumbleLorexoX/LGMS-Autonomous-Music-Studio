"""Audition one isolated performance change against the unchanged dry backing."""

import shutil
import tempfile
from pathlib import Path

import numpy as np
from scipy.io import wavfile

from bounce import digest, inspect_audio, standard_pcm
from engineering import loudness, pcm
from review import matched_previews

KINDS = {"pitch": "Pitch", "timing": "Timing"}
SKIPS = {
    "No measurable programme loudness",
    "Unverified preview levels",
    "Preview loudness mismatch",
    "Insufficient space for vocal comparison",
    "No difference remains after matching",
}


def _check(path, expected):
    if path.resolve() != path or not path.is_file() or digest(path) != expected:
        raise ValueError("Vocal comparison audio changed")


def render_context(folder, kind, report, checkpoint):
    edit = report[kind + "_preview"]
    root = folder / KINDS[kind]
    dry = folder / "OriginalComparison" / "Dry.wav"
    backing = folder / "Inputs" / "source.wav"
    alt = root / "Alternative.wav"
    inputs = [
        (dry, report["whole_mix"]["source_sha256"]),
        (backing, report["input_backups"]["source"]),
        (alt, edit["alternative_sha256"]),
    ]
    for path, sha in inputs:
        _check(path, sha)
    info = inspect_audio(dry)
    if shutil.disk_usage(folder).free < info["frames"] * info["channels"] * 24:
        return {
            "status": "skipped",
            "reason": "Insufficient space for vocal comparison",
        }
    checkpoint(kind + "_context")
    rate, bed = pcm(backing)
    sr, lead = pcm(alt)
    if (
        rate != sr
        or rate != info["rate"]
        or len(bed) != len(lead)
        or len(bed) != info["frames"]
        or max(bed.shape[1], lead.shape[1]) != info["channels"]
    ):
        raise ValueError("Vocal comparison alignment changed")
    mix = bed + lead
    del bed, lead
    gain = 0.98 / max(0.98, float(np.max(np.abs(mix))))
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        stage = Path(tmp)
        raw = stage / "Mix.wav"
        wavfile.write(raw, rate, np.rint(mix * gain * 2147483647).astype(np.int32))
        del mix
        converted = stage / "Sum.wav"
        standard_pcm(raw, converted, info)
        try:
            levels = [loudness(str(p)) for p in (dry, converted)]
            previews = matched_previews(
                stage,
                dry,
                converted,
                levels,
                lambda s: checkpoint(kind + "_context_" + s),
            )
            if previews["A"]["sha256"] == previews["B"]["sha256"]:
                raise ValueError("No difference remains after matching")
        except ValueError as exc:
            if str(exc) not in SKIPS:
                raise
            return {"status": "skipped", "reason": str(exc)}
        for path, sha in inputs:
            _check(path, sha)
        dest = root / "Context"
        dest.mkdir(mode=0o700)
        for name in ("A.wav", "B.wav"):
            (stage / name).rename(dest / name)
    return {
        "status": "preview",
        "dry_sha256": inputs[0][1],
        "backing_sha256": inputs[1][1],
        "alternative_sha256": inputs[2][1],
        "trim": gain,
        "previews": previews,
    }


def verify_context(folder, kind, report):
    edit = report[kind + "_preview"]
    ctx = edit.get("context", {})
    root = folder / KINDS[kind] / "Context"
    if (
        ctx.get("status") == "skipped"
        and ctx.get("reason") in SKIPS
        and not root.exists()
        and not root.is_symlink()
    ):
        return
    if (
        ctx.get("status") != "preview"
        or ctx["dry_sha256"] != report["whole_mix"]["source_sha256"]
        or ctx["backing_sha256"] != report["input_backups"]["source"]
        or ctx["alternative_sha256"] != edit["alternative_sha256"]
    ):
        raise ValueError("Missing or inconsistent vocal comparison")
    a, b = (ctx["previews"][k] for k in "AB")
    if not abs(a["lufs"] - b["lufs"]) <= 0.2 or a["sha256"] == b["sha256"]:
        raise ValueError("Invalid vocal comparison levels or duplicate audio")
    for name, meta in zip("AB", (a, b)):
        _check(root / (name + ".wav"), meta["sha256"])
