"""Choose the least processing that meets the delivery brief. Never chain rejected renders."""

import os
import shutil
import tempfile
from datetime import UTC, datetime
from pathlib import Path

from bounce import digest, inspect_audio, standard_pcm
from critic import evaluate
from engineering import ffmpeg, loudness
from peak_control import CEILING_DBFS, LIMIT_DB, limit_peaks
from release import release_check


def _render_level(source, path, level):
    """One actual render, including when it misses the requested delivery levels."""
    raw = path.with_suffix(".ffmpeg.wav")
    rate = inspect_audio(source)["rate"]
    ffmpeg(
        source,
        f"loudnorm=I={level:.6f}:TP=-2:LRA=11,aresample={rate}",
        "-c:a",
        "pcm_s24le",
        str(raw),
    )
    standard_pcm(raw, path, inspect_audio(raw))


def _options(baseline, target):
    desired = target - baseline["lufs"]
    room = -1.1 - baseline["dbtp"]
    if abs(desired) <= 0.5 and baseline["dbtp"] <= -1:
        return ["unchanged"]
    if desired <= room + 0.4:
        return ["gain", "loudnorm"]
    if desired + baseline["dbtp"] - CEILING_DBFS <= LIMIT_DB - 0.05:
        return ["linked peaks", "loudnorm"]
    return ["loudnorm", "corrected loudnorm"]


def select_master(source, destination, target, checkpoint):
    initial = digest(source)
    baseline = loudness(str(source))
    desired = target - baseline["lufs"]
    options = _options(baseline, target)
    trials = []
    prior = None
    level = target
    with tempfile.TemporaryDirectory(dir=destination.parent) as tmp:
        for index, method in enumerate(options):
            checkpoint("render_" + method.replace(" ", "_"))
            path = Path(tmp) / f"trial{index + 1}.wav"
            gain = None
            metrics = {}
            if method == "unchanged":
                shutil.copyfile(source, path)
            elif method == "gain":
                gain = min(desired, -1.1 - baseline["dbtp"])
                raw = Path(tmp) / "gain.wav"
                ffmpeg(
                    source,
                    f"volume={gain:.8f}dB:precision=double",
                    "-c:a",
                    "pcm_s24le",
                    str(raw),
                )
                standard_pcm(raw, path, inspect_audio(raw))
            elif method == "linked peaks":
                gain = desired
                metrics = limit_peaks(source, path, gain)
            else:
                metrics = {"requested_lufs": level}
                _render_level(source, path, level)
            checkpoint("quality_" + method.replace(" ", "_"))
            evidence = release_check(str(source), str(path), target)
            decision = evaluate(source, path, evidence)
            if (
                digest(source) != initial
                or evidence["source_sha256"] != initial
                or digest(path) != evidence["candidate_sha256"]
            ):
                raise ValueError("Inputs changed during independent checks")
            if metrics.get("affected_fraction", 0) > 0.25:
                decision["promote"] = False
                decision["reasons"].append(
                    "peak control affects more than a quarter of the track"
                )
            meters = evidence["candidate"]
            trials.append(
                dict(
                    method=method,
                    passes=int(method != "unchanged"),
                    gain_db=gain,
                    at=datetime.now(UTC).isoformat(),
                    sha256=evidence["candidate_sha256"],
                    compared_to=initial,
                    measured={key: meters[key] for key in ("lufs", "dbtp", "lra")},
                    **metrics,
                    **decision,
                )
            )
            if method == "unchanged":
                stop = "already within delivery limits"
                break
            if decision["promote"]:
                stop = "delivery limits met without a flagged regression"
                break
            if len(trials) == 2:
                stop = "two unsuccessful revisions"
                break
            if (
                decision["event_count"]
                or evidence["review"]
                or meters["lra"] < baseline.get("lra", meters["lra"]) - 2
            ):
                stop = "signal changes require listening"
                break
            if method == "loudnorm":
                error = target - meters["lufs"]
                level = max(-36, min(-6, target + error))
                if (
                    abs(error) <= 0.5
                    or abs(level - target) < 0.01
                    or meters["dbtp"] > -1
                ):
                    stop = "no justified level correction"
                    break
            prior = path
        if prior is not None:
            previous = destination.with_name("Earlier.wav")
            if digest(prior) != trials[0]["sha256"]:
                raise ValueError("Earlier trial changed")
            os.link(prior, previous)
        os.link(path, destination)
    promote = trials[-1]["promote"]
    evidence.update(
        trials=trials,
        stop_reason=stop,
        passes=sum(t["passes"] for t in trials),
        selected_file="Candidate.wav" if promote else "Premaster.wav",
        selected_sha256=evidence["candidate_sha256"] if promote else initial,
    )
    if not promote and evidence["technical_status"] == "pass":
        evidence["technical_status"] = "review"
    if not promote:
        evidence["review"].extend(
            reason
            for reason in trials[-1]["reasons"]
            if reason not in evidence["review"] + evidence["failures"]
        )
    return evidence
