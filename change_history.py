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
    return prefs.get("stem_revision") or prefs.get("vocal_revision", {})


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


def _entry(report, review):
    parent = origin(report)
    guard = report.get("revision_check", {})
    entry = {
        "version": 1,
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
        if "edits" in parent:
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
    for line in raw.splitlines(keepends=True):
        row = json.loads(line)
        if row.get("parent_history_sha256") != (
            running.hexdigest() if retained else None
        ) or (retained and row.get("parent_sha256") != retained):
            raise ValueError("Broken production history link")
        retained = row["retained_sha256"]
        if row.get("held") and retained != row.get("parent_sha256"):
            raise ValueError("Held revision changed the retained mix")
        running.update(line)
    if retained != parent:
        raise ValueError("History does not end at the previous mix")


def _payload(folder, report, review):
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
            _entry(report, review),
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        )
        + "\n"
    ).encode()
    return raw, {
        "path": NAME,
        "sha256": hashlib.sha256(raw).hexdigest(),
        "entries": raw.count(b"\n"),
    }


def write(folder, report, review):
    raw, info = _payload(folder, report, review)
    with (folder / NAME).open("xb") as out:
        out.write(raw)
    return info


def verify(folder, report, review):
    if report["change_history"] != _payload(folder, report, review)[1]:
        raise ValueError("Production history does not match the recorded decisions")
