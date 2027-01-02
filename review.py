"""Local one-shot review. No scheduler or permission changes."""

import hashlib
import json
import os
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


def publish_record(path, report, save_hash=None):
    """Record exact bytes before exposing a complete, exclusive local manifest."""
    raw = json.dumps(report, indent=2, allow_nan=False).encode("utf-8")
    with tempfile.NamedTemporaryFile(dir=path.parent) as stream:
        stream.write(raw)
        stream.flush()
        os.fsync(stream.fileno())
        if save_hash is not None:
            save_hash(hashlib.sha256(raw).hexdigest())
        os.link(stream.name, path)


PERSONAL_HOLD = "Personal blind comparisons favour the premaster for this processor"


def _processing_method(trial):
    return "loudnorm" if trial["method"] == "corrected loudnorm" else trial["method"]


def _apply_mastering_policy(report, policy):
    trial = report["trials"][-1]
    method = _processing_method(trial)
    if not trial["promote"] or method not in ("linked peaks", "loudnorm"):
        return
    pattern = policy[method]
    report["mastering_preferences"] = pattern
    report["personal_hold"] = pattern["recommendation"] == "premaster"
    if report["personal_hold"]:
        trial.update(technical_pass=True, promote=False)
        trial["reasons"].append(PERSONAL_HOLD)
        report["review"].append(PERSONAL_HOLD)
        report.update(technical_status="review", stop_reason=PERSONAL_HOLD,
                      selected_file="Premaster.wav", selected_sha256=report["source_sha256"])


def verify_mastering_policy(report, policy):
    """Verify the recorded decision against submission-time evidence without reading new votes."""
    if policy is None and "mastering_preferences" not in report and not report.get("personal_hold"):
        return
    trial = report["trials"][-1]
    method = _processing_method(trial)
    prior_pass = trial.get("technical_pass", False)
    eligible = (policy is not None and (trial["promote"] or prior_pass)
                and method in ("linked peaks", "loudnorm"))
    pattern = policy[method] if eligible else None
    held = bool(pattern and pattern["recommendation"] == "premaster")
    if (report.get("mastering_preferences") != pattern
            or report.get("personal_hold", False) is not held
            or prior_pass is not held):
        raise ValueError("Mastering preference evidence changed")
    if held and (trial["promote"] or trial["event_count"] or report["failures"]
                 or report["technical_status"] != "review"
                 or report["selected_file"] != "Premaster.wav"
                 or report["selected_sha256"] != report["source_sha256"]
                 or report["stop_reason"] != PERSONAL_HOLD
                 or trial["reasons"] != [PERSONAL_HOLD]
                 or report["review"] != [PERSONAL_HOLD]):
        raise ValueError("Invalid personal mastering hold")


def _audition(source, target_lufs, destination, checkpoint, save_hash=None, *,
              learn_mastering=False, mastering_policy=None):
    src = media(source)
    if not -30 <= target_lufs <= -10:
        raise ValueError("Choose -30 to -10 LUFS")
    spec = inspect_audio(src)
    volume = src.parent if destination is None else destination.parent
    if shutil.disk_usage(volume).free < spec["frames"] * spec["channels"] * 3 * 12:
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
        if len(report["trials"]) == 2:
            earlier = folder / "Earlier.wav"
            prior = report["trials"][0]
            report["earlier_previews"] = matched_previews(
                folder,
                a,
                earlier,
                [report["source"], prior["measured"]],
                checkpoint,
                prefix="Earlier",
            )
        if mastering_policy is not None:
            # Even a gain-only or technically rejected trial has an explicit decision.
            report["personal_hold"] = False
            _apply_mastering_policy(report, mastering_policy)
            verify_mastering_policy(report, mastering_policy)
        elif learn_mastering and report["technical_status"] == "pass":
            from listening import mastering_preferences

            method = report["trials"][-1]["method"]
            if method in ("linked peaks", "loudnorm", "corrected loudnorm"):
                processor = _processing_method(report["trials"][-1])
                prefs = mastering_preferences(processor)
                report["mastering_preferences"] = prefs
                report["personal_hold"] = prefs["recommendation"] == "premaster"
        report.update(input_sha256=original, previews=previews)
        verify_trials(folder, report)
        if (
            original != digest(src)
            or digest(a) != report["source_sha256"]
            or digest(b) != report["candidate_sha256"]
        ):
            raise ValueError("Review inputs changed")
        checkpoint("manifest")
        publish_record(folder / "Review.json", report, save_hash)
        return {
            "folder": str(folder),
            "personal_hold": report.get("personal_hold", False),
            "technical_status": report["technical_status"],
            "failures": report["failures"],
            "review": report["review"],
            "previews": previews,
            "release_approved": False,
            "selected_file": report["selected_file"],
            "trials": report["trials"],
            "stop_reason": report["stop_reason"],
            "earlier_previews": report.get("earlier_previews"),
        }
    except BaseException:
        if destination is None:
            shutil.rmtree(folder, ignore_errors=True)
        raise


def matched_previews(folder, a, b, meters, checkpoint, *, prefix=""):
    target = min(m["lufs"] - max(0, m["dbtp"] + 1.2) for m in meters)
    previews = {}
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        for label, path, stats in zip(("A", "B"), (a, b), meters):
            checkpoint("preview_" + prefix + label)
            output = folder / (prefix + label + ".wav")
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


def verify_trials(folder, report):
    """Validate new trial records, including the files retained after a second attempt."""
    if "stop_reason" not in report:
        return
    trials = report["trials"]
    if (
        len(trials) not in (1, 2)
        or not abs(report["previews"]["A"]["lufs"] - report["previews"]["B"]["lufs"])
        <= 0.2
        or any(t["compared_to"] != report["source_sha256"] for t in trials)
        or any(t["promote"] for t in trials[:-1])
        or trials[-1]["sha256"] != report["candidate_sha256"]
        or any(
            trials[-1]["measured"][k] != report["candidate"][k]
            for k in ("lufs", "dbtp", "lra")
        )
        or report["passes"] != sum(t["passes"] for t in trials)
        or not 0 <= report["passes"] <= 2
        or bool(report.get("earlier_previews")) != (len(trials) == 2)
    ):
        raise ValueError("Inconsistent mastering trials")
    if len(trials) == 2:
        levels = report["earlier_previews"]
        if not abs(levels["A"]["lufs"] - levels["B"]["lufs"]) <= 0.2:
            raise ValueError("Earlier trial previews are not matched")
        for suffix, sha in (
            ("", trials[0]["sha256"]),
            ("A", levels["A"]["sha256"]),
            ("B", levels["B"]["sha256"]),
        ):
            path = folder / ("Earlier" + suffix + ".wav")
            if path.is_symlink() or not path.is_file() or digest(path) != sha:
                raise ValueError("Earlier mastering trial changed")
