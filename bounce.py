"""Lossless GarageBand bounce -> measured candidate -> exclusive publication."""
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import wave
from pathlib import Path

from engineering import loudness
from projects import media


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def inspect_audio(path):
    formats = {".aif": "aiff", ".aiff": "aiff", ".wav": "wav"}
    fmt = formats.get(path.suffix.lower())
    if not fmt or not path.is_file():
        raise ValueError("Choose an existing standalone AIFF or PCM WAV file")
    result = subprocess.run(["ffprobe", "-v", "error", "-protocol_whitelist", "file",
                             "-f", fmt, "-select_streams", "a:0", "-show_entries",
                             "stream=codec_name,sample_rate,channels,duration_ts,time_base",
                             "-of", "json", str(path)], capture_output=True, check=True, timeout=30)
    info = json.loads(result.stdout)["streams"][0]
    rate = int(info["sample_rate"])
    if (info["channels"] not in (1, 2) or not 8000 <= rate <= 192000 or
            not info["codec_name"].startswith("pcm_") or info["time_base"] != f"1/{rate}"):
        raise ValueError("Expected uncompressed mono/stereo audio at 8–192 kHz")
    frames = int(info["duration_ts"])
    if not rate <= frames <= rate*1200:
        raise ValueError("Use a bounce lasting 1 second to 20 minutes")
    return {"rate": rate, "channels": info["channels"], "frames": frames, "format": fmt}


def standard_pcm(path, output, info):
    """Write a conventional PCM header for Python 3.11, preserving 24-bit detail."""
    raw = output.with_suffix(".raw")
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-xerror", "-n",
                    "-protocol_whitelist", "file", "-f", info["format"], "-i", str(path),
                    "-map", "0:a:0", "-f", "s24le", str(raw)], check=True, timeout=600,
                   capture_output=True)
    if raw.stat().st_size != info["frames"]*info["channels"]*3:
        raise ValueError("Decoded audio length differs from container")
    with raw.open("rb") as src, wave.open(str(output), "wb") as dest:
        dest.setparams((info["channels"], 3, info["rate"], info["frames"], "NONE", "PCM"))
        while block := src.read(6*65536):
            dest.writeframesraw(block)
    raw.unlink()


def master_bounce(source: str, destination: str, target_lufs: float = -16,
                  learn_mastering: bool = False) -> dict:
    """Measure and level an existing AIFF/WAV bounce, then verify a new 24-bit WAV.
    Save the matched review beside the destination. A held trial returns output=None
    and leaves the requested filename unused. A compliant input can pass through unchanged.
    Opt into learn_mastering to hold processing you consistently rejected in blind tests.
    """
    src, dst = media(source), media(destination)
    if dst.suffix.lower() != ".wav" or not -30 <= target_lufs <= -10:
        raise ValueError("Use a new WAV path and -30 to -10 LUFS")
    if dst.exists():
        raise FileExistsError(dst)
    if not all(shutil.which(tool) for tool in ("ffprobe", "ffmpeg")):
        raise RuntimeError("Both FFmpeg and FFprobe are needed")
    # Import locally because review and selection use the PCM helpers above.
    from review import _audition
    from project_stop import checkpoint as project_checkpoint
    from delivery_inventory import _review_files

    project_checkpoint("master input")
    original = digest(src)
    info = inspect_audio(src)
    if shutil.disk_usage(dst.parent).free < info["frames"] * info["channels"] * 3 * 13:
        raise ValueError("Insufficient free disk space for staging and verification")
    with tempfile.TemporaryDirectory(dir=dst.parent) as tmp:
        root = Path(tmp)
        review = root / "Review"
        hashes = []
        result = _audition(str(src), target_lufs, review, project_checkpoint, hashes.append,
                           learn_mastering=learn_mastering)
        manifest = review / "Review.json"
        report = json.loads(manifest.read_bytes())
        if original != digest(src) or original != report["input_sha256"]:
            raise ValueError("Source changed during render")
        expected = _review_files(report)
        expected["Review.json"] = hashes[0]
        if any(digest(review / name) != sha for name, sha in expected.items()):
            raise ValueError("Review changed during render")

        last = report["trials"][-1]
        # The selector deliberately keeps an already compliant premaster.
        # Only a byte-identical copy without other warnings can pass through.
        unchanged = (
            last["method"] == "unchanged"
            and report["candidate_sha256"] == report["source_sha256"]
            and not report["failures"] and not last["event_count"]
            and not report["source"]["silent_channel"]
            and set(report["review"]) <= {
                "identical files", "source already meets loudness and peak limits"
            }
        )
        accepted = unchanged or (
            last["promote"] and report["technical_status"] == "pass"
            and report["selected_file"] == "Candidate.wav"
            and not report.get("personal_hold")
        )
        selected = review / report["selected_file"]
        output = None
        checksum = None
        after = None
        if accepted:
            # Keep the delivery independent of the archived comparison files.
            project_checkpoint("master verification")
            verified = root / "verified.wav"
            shutil.copyfile(selected, verified)
            after = loudness(str(verified))
            if abs(after["lufs"] - target_lufs) > 0.5 or after["dbtp"] > -1:
                raise ValueError("Final output failed loudness or peak tolerance")
            checksum = digest(verified)
            if checksum != report["selected_sha256"]:
                raise ValueError("Selected audio changed during delivery")
        if digest(src) != original:
            raise ValueError("Source changed during render")
        project_checkpoint("master delivery")
        folder = Path(tempfile.mkdtemp(prefix="LGMS-Master-", dir=dst.parent)) / "Review"
        review.rename(folder)
        if accepted:
            os.link(verified, dst)
            output = str(dst)
    return {
        "before": {key: report["source"][key] for key in ("lufs", "dbtp", "lra")},
        "after": after, "output": output, "passes": report["passes"],
        "sample_rate": info["rate"], "channels": info["channels"],
        "duration_seconds": info["frames"] / info["rate"], "output_sha256": checksum,
        "source_unchanged": True, "source_sha256": original,
        "decision": "unchanged" if unchanged else "mastered" if accepted else "held",
        "personal_hold": report.get("personal_hold", False),
        "mastering_preferences": report.get("mastering_preferences"),
        "review": {**result, "folder": str(folder), "manifest_sha256": hashes[0]},
        "release_approved": False,
    }
