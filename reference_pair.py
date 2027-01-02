"""Labelled local comparisons. A reference is never eligible for promotion or a vote."""

import math
import shutil
import wave

from bounce import digest
from engineering import loudness
from review import matched_previews


def geometry(path):
    with wave.open(str(path)) as stream:
        return {
            "rate": stream.getframerate(),
            "frames": stream.getnframes(),
            "channels": stream.getnchannels(),
        }


def render_reference(folder, retained, reference, expected, checkpoint):
    checkpoint("reference_listening")
    sources = (retained, reference)
    record = {"retained_sha256": digest(retained), "reference_sha256": expected}
    if digest(reference) != expected:
        raise ValueError("Reference changed")
    try:
        reference_meter = loudness(str(reference))
    except ValueError as exc:
        if str(exc) != "No measurable programme loudness":
            raise
        return {**record, "status": "unmeasurable"}
    root = folder / "ReferenceComparison"
    size = sum(p.stat().st_size for p in sources)
    if shutil.disk_usage(folder).free < size * 10:
        raise ValueError("Insufficient space for reference previews")
    root.mkdir(mode=0o700)
    meters = [loudness(str(retained)), reference_meter]
    levels = matched_previews(
        root, *sources, meters, lambda stage: checkpoint("reference_" + stage)
    )
    record.update(status="matched", previews=levels, original_levels=meters)
    verify_reference(folder, retained, reference, expected, record)
    return record


def verify_reference(folder, retained, reference, expected, record):
    root = folder / "ReferenceComparison"
    if (
        record["reference_sha256"] != expected
        or digest(reference) != expected
        or record["retained_sha256"] != digest(retained)
    ):
        raise ValueError("Reference comparison inputs changed")
    if record["status"] == "unmeasurable":
        if root.exists() or root.is_symlink() or "previews" in record:
            raise ValueError("Unexpected reference previews")
        return
    if record["status"] != "matched" or root.resolve() != root or not root.is_dir():
        raise ValueError("Missing reference comparison")
    levels = record["previews"]
    if not abs(levels["A"]["lufs"] - levels["B"]["lufs"]) <= 0.2:
        raise ValueError("Reference preview loudness mismatch")
    meters = record["original_levels"]
    target = min(m["lufs"] - max(0, m["dbtp"] + 1.2) for m in meters)
    for label, source, meter in zip("AB", (retained, reference), meters, strict=True):
        path = root / (label + ".wav")
        item = levels[label]
        if (
            path.is_symlink()
            or not path.is_file()
            or digest(path) != item["sha256"]
            or geometry(path) != geometry(source)
            or not all(
                math.isfinite(m[k])
                for m in (meter, item)
                for k in ("lufs", "lra", "dbtp")
            )
            or not math.isclose(item["gain_db"], target - meter["lufs"], abs_tol=1e-7)
            or abs(item["lufs"] - target) > 0.2
            or item["dbtp"] > -1
        ):
            raise ValueError("Reference preview changed or outside delivery limits")
