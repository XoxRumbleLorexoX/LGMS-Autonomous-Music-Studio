"""Try bounded alternatives from the premaster. Keep the original on uncertainty."""

import os
import shutil
import tempfile
from pathlib import Path

from bounce import digest, inspect_audio, master_bounce, standard_pcm
from critic import evaluate
from engineering import ffmpeg, loudness
from release import release_check


def select_master(source, destination, target, checkpoint):
    initial = digest(source)
    baseline = loudness(str(source))
    desired = target - baseline["lufs"]
    room = -1.1 - baseline["dbtp"]
    if abs(desired) <= 0.5 and baseline["dbtp"] <= -1:
        options = ["unchanged"]
    elif desired <= room + 0.4:
        options = ["gain", "loudnorm"]
    else:
        options = ["loudnorm"]
    trials = []
    with tempfile.TemporaryDirectory(dir=destination.parent) as tmp:
        for method in options:
            checkpoint("render_" + method)
            path = Path(tmp) / (method + ".wav")
            passes = 1
            gain = None
            if method == "unchanged":
                shutil.copyfile(source, path)
                passes = 0
            elif method == "gain":
                gain = min(desired, room)
                raw = Path(tmp) / "raw.wav"
                ffmpeg(
                    source,
                    f"volume={gain:.8f}dB:precision=double",
                    "-c:a",
                    "pcm_s24le",
                    str(raw),
                )
                standard_pcm(raw, path, inspect_audio(raw))
            else:
                try:
                    passes = master_bounce(str(source), str(path), target)["passes"]
                except ValueError as exc:
                    if not trials or not str(exc).startswith(
                        ("Master failed release thresholds", "Final output failed")
                    ):
                        raise
                    trials.append(
                        {
                            "method": method,
                            "promote": False,
                            "reasons": ["failed delivery limits"],
                        }
                    )
                    break
            checkpoint("quality_" + method)
            evidence = release_check(str(source), str(path), target)
            decision = evaluate(source, path, evidence)
            if (
                digest(source) != initial
                or digest(path) != evidence["candidate_sha256"]
            ):
                raise ValueError("Inputs changed during independent checks")
            trials.append(
                dict(
                    method=method,
                    passes=passes,
                    gain_db=gain,
                    sha256=evidence["candidate_sha256"],
                    **decision,
                )
            )
            selected = path
            report = evidence
            if decision["promote"] or decision["event_count"] or report["review"]:
                break
        os.link(selected, destination)
    promote = trials[-1]["promote"]
    report.update(
        trials=trials,
        passes=sum(t.get("passes", 0) for t in trials),
        selected_file="Candidate.wav" if promote else "Premaster.wav",
        selected_sha256=report["candidate_sha256"] if promote else initial,
    )
    if not promote and report["technical_status"] == "pass":
        report["technical_status"] = "review"
        report["review"].extend(trials[-1]["reasons"])
    return report
