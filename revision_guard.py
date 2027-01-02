"""Compare a vocal or stem revision with the retained mix the listener started from."""

import shutil
from pathlib import Path

from bounce import digest
from critic import compare_sections
from projects import media
from reference_pair import geometry
from release import release_check
from review import matched_previews


def _decision(check, local):
    errors = list(check["failures"])
    concerns = list(check["review"])
    if check["event_count"]:
        concerns.append("Local level or mono compatibility change")
    if check["candidate"]["lra"] < check["source"]["lra"] - 2:
        concerns.append("More than 2 LU of loudness range lost")
    if local != "pass":
        concerns.append("Revised mix did not clear its own technical checks")
    status = "fail" if errors or local == "fail" else "review" if concerns else "pass"
    return {
        "status": status,
        "keep_parent": status != "pass",
        "reasons": errors + concerns,
    }


def _check(path, expected):
    if path.resolve() != path or not path.is_file() or digest(path) != expected:
        raise ValueError("Revision comparison audio changed")


def checkpoint_origin(prefs):
    """Older vocal jobs copied their comparison audio only after mastering."""
    origin = prefs.get("vocal_revision", {})
    return prefs.get("stem_revision") or (
        origin if origin.get("parent_bundle") else None
    )


def parent_files(root, receipt):
    from stem_session import pin_bundle

    if receipt["retained"] == "OriginalComparison/Dry.wav" and not receipt.get(
        "dry_stem_session"
    ):
        raise ValueError("This older session has no editable dry balance")
    if receipt["retained"] == "Revision/Parent.wav" and not receipt.get(
        "previous_premaster"
    ):
        raise ValueError("Previous balance lacks a verified premaster and controls")
    session = media(root / receipt["stem_session"])
    _, bundle = pin_bundle(session, receipt["stem_session_sha256"])
    return {
        "parent_premaster": str(media(root / receipt["premaster"])),
        "parent_premaster_sha256": receipt["premaster_sha256"],
        "parent_session": str(session),
        "parent_bundle": bundle,
        "parent_session_sha256": receipt["stem_session_sha256"],
    }


def backup_parent(folder, origin):
    parent = media(origin["parent_mix"])
    _check(parent, origin["parent_sha256"])
    root = folder / "Revision"
    if shutil.disk_usage(folder).free < 8 * parent.stat().st_size:
        raise ValueError("Insufficient space for revision comparison")
    root.mkdir(mode=0o700)
    previous = root / "Parent.wav"
    with parent.open("rb") as src, previous.open("xb") as dst:
        shutil.copyfileobj(src, dst)
    _check(previous, origin["parent_sha256"])
    if sha := origin.get("parent_premaster_sha256"):
        source = media(origin["parent_premaster"])
        _check(source, sha)
        saved = root / "ParentPremaster.wav"
        with source.open("rb") as src, saved.open("xb") as dst:
            shutil.copyfileobj(src, dst)
        _check(saved, sha)
        if geometry(saved) != geometry(previous):
            raise ValueError("Previous premaster geometry mismatch")
    return previous


def _origin(report):
    prefs = report["preferences"]
    return prefs.get("stem_revision") or prefs["vocal_revision"]


def render_guard(folder, report, checkpoint):
    origin = _origin(report)
    checkpoint("revision_baseline")
    candidate = Path(report["retained"])
    stem = "stem_revision" in report["preferences"]
    root = folder / "Revision"
    previous = (
        root / "Parent.wav"
        if checkpoint_origin(report["preferences"])
        else backup_parent(folder, origin)
    )
    _check(previous, origin["parent_sha256"])
    if geometry(previous) != geometry(candidate):
        raise ValueError("Revision geometry mismatch")
    checkpoint("revision_check")
    check = release_check(str(previous), str(candidate))
    a, b = check["source"], check["candidate"]
    # Pitch and timing edits intentionally decorrelate waveforms across takes.
    events = [
        e
        for e in compare_sections(previous, candidate, b["lufs"] - a["lufs"])
        if stem or e["issue"] != "negative waveform correlation"
    ]
    check.update(events=events[:100], event_count=len(events))
    check["previews"] = matched_previews(
        root, previous, candidate, (a, b), lambda s: checkpoint("revision_" + s)
    )
    local = report["technical_status"]
    decision = _decision(check, local)
    report["revision_check"] = {
        "comparison": check,
        "local_status": local,
        "local_mix": str(candidate),
        **decision,
    }
    report["technical_status"] = decision["status"]
    report["priorities"].extend(decision["reasons"])
    if decision["keep_parent"]:
        report["retained"] = str(previous)
    verify_guard(folder, report)


def verify_guard(folder, report):
    origin = _origin(report)
    decision = report["revision_check"]
    check = decision["comparison"]
    root = folder / "Revision"
    previous = root / "Parent.wav"
    local = Path(decision["local_mix"])
    if "stem_revision" in report["preferences"]:
        expected = report["selected_sha256"]
        if (
            not report.get("stem_bundle")
            or local.parent != folder / "Review"
            or local.name not in ("Premaster.wav", "Candidate.wav")
        ):
            raise ValueError("Invalid stem revision selection")
    else:
        whole = report["whole_mix"]
        expected = (
            whole["candidate_sha256"]
            if whole["technical_status"] == "pass"
            else whole["source_sha256"]
        )
    if (
        check["source_sha256"] != origin["parent_sha256"]
        or check["candidate_sha256"] != expected
        or check["event_count"] < 0
        or min(check["event_count"], 100) != len(check["events"])
    ):
        raise ValueError("Revision inputs or events changed")
    recomputed = _decision(check, decision["local_status"])
    if (
        any(decision[key] != value for key, value in recomputed.items())
        or report["technical_status"] != recomputed["status"]
        or report["retained"] != str(previous if recomputed["keep_parent"] else local)
    ):
        raise ValueError("Revision decision changed")
    _check(previous, origin["parent_sha256"])
    _check(local, expected)
    levels = check["previews"]
    if not abs(levels["A"]["lufs"] - levels["B"]["lufs"]) <= 0.2:
        raise ValueError("Revision preview levels differ")
    for label in "AB":
        path = root / (label + ".wav")
        _check(path, levels[label]["sha256"])
        if not levels[label]["dbtp"] <= -1 or geometry(path) != geometry(previous):
            raise ValueError("Invalid revision preview")
