"""Portable decision history, separate from private paths and listening comments."""

import hashlib
import json
import shutil
from pathlib import Path

from bounce import digest
from projects import media

NAME = "ChangeHistory.jsonl"
PRIOR = "Revision/ParentHistory.jsonl"


def origin(report):
    prefs = report.get("preferences", {})
    return (
        prefs.get("transition_revision")
        or prefs.get("stem_revision")
        or prefs.get("vocal_revision", {})
    )


def backup(folder, previous):
    if sha := previous.get("parent_history_sha256"):
        src = media(previous["parent_history"])
        if (
            src.name != NAME
            or not src.is_file()
            or src.stat().st_nlink != 1
            or digest(src) != sha
        ):
            raise ValueError("Previous production history changed")
        with src.open("rb") as before, (folder / PRIOR).open("xb") as copy:
            shutil.copyfileobj(before, copy)
        if digest(folder / PRIOR) != sha:
            raise ValueError("History changed during backup")


def _comparison(kind, check, retained_pair=False, findings=None):
    levels = check["previews"]
    findings = check if findings is None else findings
    return {
        "stage": kind,
        "preview_b": "retained mix" if retained_pair else "proposal",
        "preview_lufs": [levels[label]["lufs"] for label in "AB"],
        "event_count": findings.get("event_count", 0),
        "first_events": findings.get("events", [])[:3],
        "source_sha256": check["source_sha256"],
        "candidate_sha256": check["candidate_sha256"],
    }


def _evidence(entry, report, review, guard):
    reasons = list(guard.get("reasons", []))
    comparisons = []
    if guard:
        comparisons.append(_comparison("previous mix", guard["comparison"]))
        if chain := guard.get("chain_comparison"):
            comparisons.append(_comparison("starting mix", chain, guard["keep_parent"]))
    if whole := report.get("whole_mix"):
        comparisons.append(_comparison("original balance", whole))
        reasons.extend(whole["failures"] + whole["review"])
    reasons.extend(review["failures"] + review["review"])
    for t, fields in zip(review["trials"], entry["mastering"], strict=True):
        fields.update(
            event_count=t.get("event_count", 0), first_events=t.get("events", [])[:3]
        )
    comparisons.append(_comparison("mastering", review, findings=review["trials"][-1]))
    choice = {
        "previous mix": "Previous mix restored",
        "Dry.wav": "Original vocal balance retained",
        "Baseline.wav": "Pre-edit bounce retained",
        "Premaster.wav": "Premaster retained",
        "Candidate.wav": "Mastering candidate retained",
    }[entry["retained"]]
    return {
        "choice": choice,
        "reasons": list(dict.fromkeys(reasons)),
        "target_lufs": review["target_lufs"],
        "ceiling_dbtp": review["ceiling_dbtp"],
        "comparisons": comparisons,
    }


def _entry(report, review, version=2):
    parent = origin(report)
    guard = report.get("revision_check", {})
    entry = {
        "version": version,
        "at": report["history"][-1]["at"],
        "stages": report["history"],
        "recovered": bool(report.get("recovered_from_master")),
        "inputs": report["input_backups"],
        "retained_sha256": report["playback"]["source_sha256"],
        "retained": "previous mix"
        if guard.get("keep_parent")
        else Path(report["retained"]).name,
        "technical_status": report["technical_status"],
        "release_approved": False,
        "mastering": [
            {
                k: t[k]
                for k in (
                    "at",
                    "method",
                    "gain_db",
                    "measured",
                    "promote",
                    "reasons",
                    "sha256",
                )
                if k in t
            }
            for t in review["trials"]
        ],
        "stop_reason": review["stop_reason"],
        "kind": "stem mix" if report.get("stem_bundle") else "stereo",
    }
    if "room" in report:
        entry["room"] = report["room"]
    if "vocal" in report:
        entry.update(
            kind="vocal mix",
            bus_gain_db=report["vocal"]["bus_gain_db"],
            max_backing_cut_db=report["vocal"]["maximum_backing_reduction_db"],
            max_deess_db=report["deess"].get("applied_peak_cut_db", 0),
        )
    if item := report.get("mixer"):
        entry.update(kind="mixer", before=item["before"], after=item["after"])
    if item := report.get("arrangement"):
        entry.update(
            kind="arrangement",
            feel=item["feel"],
            parts=[
                {k: s[k] for k in ("track", "part", "count")} for s in item["slots"]
            ],
        )
    if guard:
        entry.update(
            parent_sha256=parent["parent_sha256"],
            parent_history_sha256=parent.get("parent_history_sha256"),
            proposed_sha256=guard["comparison"]["candidate_sha256"],
            held=guard["keep_parent"],
            reasons=guard["reasons"],
        )
        if "automation" in parent:
            entry.update(
                kind="transition revision",
                edit=parent["edit"],
                automation=parent["automation"],
                trial=parent["trial"],
                decision_sha256=parent["decision_sha256"],
            )
        elif "edits" in parent:
            entry.update(
                kind="stem revision",
                edits=parent["edits"],
                sections=parent.get("balance_review", {}).get("sections", []),
            )
        else:
            entry.update(kind="vocal revision", edit=parent["edit"])
        if check := guard.get("chain_comparison"):
            entry.update(
                starting_sha256=check["source_sha256"],
                cumulative_events=check["events"],
            )
    if version == 2:
        entry["evidence"] = _evidence(entry, report, review, guard)
    return entry


def describe(item):
    changes = []
    for edit in item.get("edits", []):
        values = []
        if "mute" in edit:
            values.append("mute" if edit["mute"] else "unmute")
        if "gain_db" in edit:
            values.append(f"{edit['gain_db']:+g} dB")
        if "balance" in edit:
            values.append(f"balance {edit['balance']:+g}")
        if "automation" in edit:
            values.append(f"{len(edit['automation'])} automation points")
        changes.append(f"Track {edit['track']} · " + ", ".join(values))
    return " / ".join(changes) or item.get("edit", item["kind"])


def _validate_chain(raw, parent):
    running = hashlib.sha256()
    retained = None
    held = kept = consecutive = 0
    for line in raw.splitlines(keepends=True):
        row = json.loads(line)
        if row.get("parent_history_sha256") != (
            running.hexdigest() if retained else None
        ) or (retained and row.get("parent_sha256") != retained):
            raise ValueError("Broken production history link")
        retained = row["retained_sha256"]
        if "held" in row:
            if (
                type(row["held"]) is not bool
                or not row.get("parent_sha256")
                or not row.get("proposed_sha256")
            ):
                raise ValueError("Incomplete revision decision")
            if row["held"]:
                held += 1
                consecutive += 1
            else:
                kept += 1
                consecutive = 0
        elif row.get("parent_history_sha256"):
            raise ValueError("Missing revision decision")
        if row.get("held") and retained != row.get("parent_sha256"):
            raise ValueError("Held revision changed the retained mix")
        if row.get("held") is False and retained != row.get("proposed_sha256"):
            raise ValueError("Accepted revision differs from its proposal")
        if row.get("release_approved") is not False or row.get("version") not in (1, 2):
            raise ValueError("Invalid production history record")
        running.update(line)
    if retained != parent:
        raise ValueError("History does not end at the previous mix")
    return {
        "held_revisions": held,
        "kept_revisions": kept,
        "consecutive_holds": consecutive,
    }


def _payload(folder, report, review, version):
    previous = origin(report)
    raw = b""
    if sha := previous.get("parent_history_sha256"):
        path = folder / PRIOR
        if path.resolve() != path or not path.is_file() or path.stat().st_nlink != 1:
            raise ValueError("Missing previous production history")
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != sha or not raw.endswith(b"\n"):
            raise ValueError("Previous production history changed")
        _validate_chain(raw, previous["parent_sha256"])
    raw += (
        json.dumps(
            _entry(report, review, version),
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        )
        + "\n"
    ).encode()
    return raw, {
        **({"version": 2} if version == 2 else {}),
        "path": NAME,
        "sha256": hashlib.sha256(raw).hexdigest(),
        "entries": raw.count(b"\n"),
    }


def write(folder, report, review):
    raw, info = _payload(folder, report, review, 2)
    with (folder / NAME).open("xb") as out:
        out.write(raw)
    return info


def verify(folder, report, review):
    version = report["change_history"].get("version", 1)
    if (
        version not in (1, 2)
        or report["change_history"] != _payload(folder, report, review, version)[1]
    ):
        raise ValueError("Production history does not match the recorded decisions")


def summary(row):
    """Keep the mastering decision distinct from the final retained mix."""
    evidence = row.get("evidence", {})
    result = {
        "at": row["at"],
        "attempt": describe(row),
        "technical_status": row["technical_status"],
        "retained": row["retained"],
        "retained_sha256": row["retained_sha256"],
        "decision": evidence.get("choice", row["retained"]),
        "reasons": evidence.get("reasons", row.get("reasons", [])),
        "mastering_stop": row["stop_reason"],
        "mastering": row["mastering"],
        "comparisons": evidence.get("comparisons", []),
        "recovered": row["recovered"],
        "legacy": row["version"] == 1,
    }
    if "room" in row:
        result["room"] = row["room"]
    if "held" in row:
        result.update(
            held=row["held"],
            proposed_sha256=row["proposed_sha256"],
            parent_sha256=row["parent_sha256"],
        )
    if evidence:
        result.update(
            target_lufs=evidence["target_lufs"], ceiling_dbtp=evidence["ceiling_dbtp"]
        )
    return result


def production_history(
    job: str = "",
    folder: str = "",
    expected_sha256: str = "",
    limit: int = 12,
    offset: int = 0,
) -> dict:
    """Recheck a completed queue job or local delivery folder and explain its decisions. Supply the saved Production.json hash for a moved folder. Offset skips newest runs. Pages contain up to 25 runs in chronological order. Technical results only."""
    from delivery_inventory import _file, verify_delivery

    if (
        type(limit) is not int
        or not 1 <= limit <= 25
        or type(offset) is not int
        or offset < 0
    ):
        raise ValueError("Use a limit of 1–25 and a nonnegative offset")
    receipt = verify_delivery(folder, expected_sha256, job)
    info = receipt.get("change_history")
    if not info:
        raise ValueError("This delivery predates portable production history")
    root = Path(receipt["manifest"]).parent
    raw = _file(root, NAME).read_bytes()
    if hashlib.sha256(raw).hexdigest() != info["sha256"]:
        raise ValueError("Production history changed during verification")
    lines = raw.splitlines()
    retained = _file(root, receipt["retained"])
    final = digest(retained)
    totals = _validate_chain(raw, final)
    if digest(_file(root, "Production.json")) != receipt["manifest_sha256"]:
        raise ValueError("Production manifest changed during history review")
    end = max(0, len(lines) - offset)
    start = max(0, end - limit)
    rows = [{"run": i + 1, **summary(json.loads(lines[i]))} for i in range(start, end)]
    return {
        "manifest_sha256": receipt["manifest_sha256"],
        "worker_hash_checked": receipt["worker_hash_checked"],
        "external_hash_checked": receipt["external_hash_checked"],
        "total_runs": len(lines),
        **totals,
        "runs": rows,
        "next_offset": len(lines) - start if start else None,
        "retained": receipt["retained"],
        "retained_sha256": final,
        "listening_required": True,
        "release_approved": False,
    }
