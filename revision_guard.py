"""Compare a vocal, transition or stem revision with the retained mix the listener started from."""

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
    return (
        prefs.get("transition_revision")
        or prefs.get("stem_revision")
        or (origin if origin.get("parent_bundle") else None)
    )


def parent_files(root, receipt, *, require_session=True):
    from stem_session import pin_bundle

    if receipt["retained"] == "OriginalComparison/Dry.wav" and not receipt.get(
        "dry_stem_session"
    ):
        raise ValueError("This older session has no editable dry balance")
    if receipt["retained"] == "Revision/Parent.wav" and not receipt.get(
        "previous_premaster"
    ):
        raise ValueError("Previous balance lacks a verified premaster and controls")
    controls = {}
    if require_session:
        session = media(root / receipt["stem_session"])
        _, bundle = pin_bundle(session, receipt["stem_session_sha256"])
        controls = {
            "parent_session": str(session),
            "parent_bundle": bundle,
            "parent_session_sha256": receipt["stem_session_sha256"],
        }
    history = receipt.get("change_history")
    return {
        **(
            {
                "parent_history": str(media(root / history["path"])),
                "parent_history_sha256": history["sha256"],
            }
            if history
            else {}
        ),
        "parent_premaster": str(media(root / receipt["premaster"])),
        "parent_premaster_sha256": receipt["premaster_sha256"],
        **controls,
    }


def backup_parent(folder, origin):
    parent = media(origin["parent_mix"])
    _check(parent, origin["parent_sha256"])
    root = folder / "Revision"
    if shutil.disk_usage(folder).free < 8 * parent.stat().st_size:
        raise ValueError("Insufficient space for revision comparison")
    root.mkdir(mode=0o700)
    import change_history

    change_history.backup(folder, origin)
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
    if source := origin.get("chain_source"):
        starting = media(source)
        _check(starting, origin["chain_sha256"])
        baseline = root / "Baseline.wav"
        with starting.open("rb") as src, baseline.open("xb") as dst:
            shutil.copyfileobj(src, dst)
        _check(baseline, origin["chain_sha256"])
        if geometry(baseline) != geometry(previous):
            raise ValueError("Chain baseline geometry mismatch")
    return previous


def _origin(report):
    prefs = report["preferences"]
    return (
        prefs.get("transition_revision")
        or prefs.get("stem_revision")
        or prefs["vocal_revision"]
    )


def _combined(check, local, chain):
    decision = _decision(check, local)
    if chain:
        cumulative = _decision(chain, "pass")
        if cumulative["keep_parent"]:
            decision["keep_parent"] = True
            if decision["status"] != "fail":
                decision["status"] = cumulative["status"]
            decision["reasons"].extend(
                "Since starting mix · " + reason for reason in cumulative["reasons"]
            )
    return decision


def _compare(first, candidate, stem):
    check = release_check(str(first), str(candidate))
    delta = check["candidate"]["lufs"] - check["source"]["lufs"]
    # Pitch and timing edits intentionally decorrelate waveforms across takes.
    events = [
        e
        for e in compare_sections(first, candidate, delta, short_checks=True)
        if stem or e["issue"] != "negative waveform correlation"
    ]
    check.update(events=events[:100], event_count=len(events))
    return check


def render_guard(folder, report, checkpoint):
    origin = _origin(report)
    checkpoint("revision_baseline")
    candidate = Path(report["retained"])
    stem = (
        "stem_revision" in report["preferences"]
        or "transition_revision" in report["preferences"]
    )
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
    check = _compare(previous, candidate, stem)
    a, b = check["source"], check["candidate"]
    check["previews"] = matched_previews(
        root, previous, candidate, (a, b), lambda s: checkpoint("revision_" + s)
    )
    local = report["technical_status"]
    chain = None
    if origin.get("chain_source"):
        checkpoint("chain_comparison")
        baseline = root / "Baseline.wav"
        _check(baseline, origin["chain_sha256"])
        chain = _compare(baseline, candidate, True)
    decision = _combined(check, local, chain)
    if chain:
        held = decision["keep_parent"]
        chain["retained_sha256"] = check[
            "source_sha256" if held else "candidate_sha256"
        ]
        chain["previews"] = matched_previews(
            root,
            baseline,
            previous if held else candidate,
            (chain["source"], a if held else b),
            checkpoint,
            prefix="Chain",
        )

    report["revision_check"] = {
        "comparison": check,
        **({"chain_comparison": chain} if chain else {}),
        "local_status": local,
        "local_mix": str(candidate),
        **decision,
    }
    report["technical_status"] = decision["status"]
    report["priorities"].extend(decision["reasons"])
    if decision["keep_parent"]:
        report["retained"] = str(previous)
    verify_guard(folder, report)


def verify_chain_decision(origin, decision, retained_hash):
    chain = decision.get("chain_comparison")
    if bool(chain) != bool(origin.get("chain_source")):
        raise ValueError("Chain comparison missing or unexpected")
    if not chain:
        return
    check = decision["comparison"]
    if (
        chain["source_sha256"] != origin["chain_sha256"]
        or chain["candidate_sha256"] != check["candidate_sha256"]
        or chain["retained_sha256"] != retained_hash
        or chain["event_count"] < 0
        or min(chain["event_count"], 100) != len(chain["events"])
    ):
        raise ValueError("Chain inputs or events changed")
    levels = chain["previews"]
    if not abs(levels["A"]["lufs"] - levels["B"]["lufs"]) <= 0.2 or not all(
        levels[name]["dbtp"] <= -1 for name in "AB"
    ):
        raise ValueError("Chain preview levels changed")
    expected = _combined(check, decision["local_status"], chain)
    if any(decision[k] != value for k, value in expected.items()):
        raise ValueError("Chain decision changed")


def verify_guard(folder, report):
    origin = _origin(report)
    decision = report["revision_check"]
    check = decision["comparison"]
    root = folder / "Revision"
    previous = root / "Parent.wav"
    local = Path(decision["local_mix"])
    transition = "transition_revision" in report["preferences"]
    if "stem_revision" in report["preferences"] or (
        transition and "whole_mix" not in report
    ):
        expected = report["selected_sha256"]
        if (
            (not transition and not report.get("stem_bundle"))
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
    chain = decision.get("chain_comparison")
    verify_chain_decision(
        origin,
        decision,
        origin["parent_sha256"] if decision["keep_parent"] else expected,
    )
    if chain:
        _check(root / "Baseline.wav", origin["chain_sha256"])
        _verify_levels(root, chain["previews"], previous, "Chain")
    recomputed = _combined(check, decision["local_status"], chain)
    if (
        any(decision[key] != value for key, value in recomputed.items())
        or report["technical_status"] != recomputed["status"]
        or report["retained"] != str(previous if recomputed["keep_parent"] else local)
    ):
        raise ValueError("Revision decision changed")
    _check(previous, origin["parent_sha256"])
    _check(local, expected)
    _verify_levels(root, check["previews"], previous, "")


def _verify_levels(root, levels, previous, prefix):
    if not abs(levels["A"]["lufs"] - levels["B"]["lufs"]) <= 0.2:
        raise ValueError("Revision preview levels differ")
    for label in "AB":
        path = root / (prefix + label + ".wav")
        _check(path, levels[label]["sha256"])
        if not levels[label]["dbtp"] <= -1 or geometry(path) != geometry(previous):
            raise ValueError("Invalid revision preview")
