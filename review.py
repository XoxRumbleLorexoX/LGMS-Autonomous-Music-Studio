"""Local one-shot review. No scheduler or permission changes."""

import json
import shutil
import tempfile
from pathlib import Path

from bounce import digest, inspect_audio, standard_pcm
from engineering import ffmpeg, loudness
from projects import media
from selection import select_master


def audition(source: str, target_lufs: float = -16) -> dict:
    """Create private premaster, candidate, gain-matched listening WAVs and QA from one PCM WAV or AIFF."""
    return _audition(source, target_lufs, None, lambda stage: None)


def _audition(source, target_lufs, destination, checkpoint):
    src = media(source)
    if not -30 <= target_lufs <= -10:
        raise ValueError("Choose -30 to -10 LUFS")
    spec = inspect_audio(src)
    if shutil.disk_usage(src.parent).free < spec["frames"] * spec["channels"] * 3 * 9:
        raise ValueError("Insufficient space for review")
    original = digest(src)
    if destination is None:
        folder = Path(tempfile.mkdtemp(prefix="LGMS-Review-", dir=src.parent))
    else:
        folder = destination
        folder.mkdir(mode=0o700)
    try:
        a, b = folder / "Premaster.wav", folder / "Candidate.wav"
        standard_pcm(src, a, spec)
        checkpoint("master")
        report = select_master(a, b, target_lufs, checkpoint)
        meters = [report["source"], report["candidate"]]
        previews = matched_previews(folder, a, b, meters, checkpoint)
        if (
            original != digest(src)
            or digest(a) != report["source_sha256"]
            or digest(b) != report["candidate_sha256"]
        ):
            raise ValueError("Review inputs changed")
        checkpoint("manifest")
        report.update(input_sha256=original, previews=previews)
        with (folder / "Review.json").open("x") as f:
            json.dump(report, f, indent=2, allow_nan=False)
        return {
            "folder": str(folder),
            "technical_status": report["technical_status"],
            "failures": report["failures"],
            "review": report["review"],
            "previews": previews,
            "release_approved": False,
            "selected_file": report["selected_file"],
            "trials": report["trials"],
        }
    except BaseException:
        if destination is None:
            shutil.rmtree(folder, ignore_errors=True)
        raise


def matched_previews(folder, a, b, meters, checkpoint):
    target = min(m["lufs"] - max(0, m["dbtp"] + 1.2) for m in meters)
    previews = {}
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        for label, path, stats in zip(("A", "B"), (a, b), meters):
            checkpoint("preview_" + label)
            output = folder / (label + ".wav")
            raw = Path(tmp) / (label + ".wav")
            gain = target - stats["lufs"]
            ffmpeg(
                path,
                f"volume={gain:.8f}dB:precision=double",
                "-c:a",
                "pcm_s24le",
                str(raw),
            )
            standard_pcm(raw, output, inspect_audio(raw))
            measurement = loudness(str(output))
            if measurement["dbtp"] > -1 or abs(measurement["lufs"] - target) > 0.2:
                raise ValueError("Unverified preview levels")
            previews[label] = {
                **measurement,
                "gain_db": gain,
                "sha256": digest(output),
            }
    if abs(previews["A"]["lufs"] - previews["B"]["lufs"]) > 0.2:
        raise ValueError("Preview loudness mismatch")
    return previews
