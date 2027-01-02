"""Opt-in acceptance tracking. A synthetic test run cannot automatically enrol itself."""

import argparse
import hashlib
import json
import platform
import sqlite3
import subprocess
import tempfile
import time
import unicodedata
import wave
from collections import Counter
from pathlib import Path

from bounce import digest
from jobs import database, folder, get, review_dir, verify_output
from listening import _pair_specs, _render_pair, _summary, replay_pair
from projects import fingerprint, local, media, verify_session


def schema(db):
    db.execute("""CREATE TABLE IF NOT EXISTS acceptance(
      original TEXT PRIMARY KEY, session TEXT UNIQUE, candidate TEXT UNIQUE, trial TEXT UNIQUE,
      project_hash TEXT UNIQUE, listener TEXT UNIQUE, recorded REAL, prompts INTEGER,
      status TEXT, notes TEXT)""")


def inspect_actions(work):
    """An export alone is not evidence of an editable production round trip."""
    log = work.parent / "actions.jsonl"
    if log.is_symlink() or not log.is_file():
        raise ValueError("Missing studio log")
    sequence = [
        "gb_open_project",
        "gb_save_project",
        "gb_close_project",
        "gb_open_project",
        "gb_export_song",
    ]
    pending = None
    for _, provider, tool, status in map(json.loads, log.read_text().splitlines()):
        if status == "started" and pending is None:
            pending = (provider, tool)
        elif status == "returned" and pending == (provider, tool):
            pending = None
            if sequence and provider == "visualfart" and tool == sequence[0]:
                sequence.pop(0)
        else:
            raise ValueError("Unresolved or failed action in session")
    if sequence or pending:
        raise ValueError("Missing save, reopen and export evidence")


def check_mixer_evidence(work, report, first, edited):
    if "arrangement" in report:
        if (
            first != work.parent / "Baseline.wav"
            or digest(first) != report["whole_mix"]["source_sha256"]
            or edited != report["arrangement"]["working_sha256"]
        ):
            raise ValueError(
                "Arrangement trial must match the baseline and saved working copy"
            )
        return
    if "mixer" not in report:
        return
    if (
        first != work.parent / "Baseline.wav"
        or digest(first) != report["whole_mix"]["source_sha256"]
        or edited != report["mixer"]["working_sha256"]
    ):
        raise ValueError(
            "Mixer trial must match the pre-edit export and saved working copy"
        )


def _session(working, job):
    work = local(working)
    if not verify_session(str(work))["changed"]:
        raise ValueError("No saved change")
    inspect_actions(work)
    record = json.loads((work.parent / "snapshot.json").read_text())
    with database() as db:
        row = get(db, job)
    if row["state"] != "complete" or not row["sha"].startswith("pass:"):
        raise ValueError("A verified passing production job is required")
    manifest = folder(row) / "Production.json"
    if (
        manifest.is_symlink()
        or not manifest.is_file()
        or manifest.stat().st_size > 2_000_000
    ):
        raise ValueError("Missing or invalid production manifest")
    raw = manifest.read_bytes()
    if verify_output(row) != "pass" or manifest.read_bytes() != raw:
        raise ValueError("A verified passing production job is required")
    report = json.loads(raw)
    selected = media(report["selected"])
    if (
        selected.parent != review_dir(row)
        or not selected.is_relative_to(work.parent)
        or media(report["retained"]) != selected
        or selected.name != "Candidate.wav"
        or digest(selected) != report["selected_sha256"]
    ):
        raise ValueError("Expected production files in this session")
    return work, record, row, report, selected, raw


def _recheck(work, record, row, raw, edited):
    if (
        not verify_session(str(work))["changed"]
        or fingerprint(work) != edited
        or json.loads((work.parent / "snapshot.json").read_text()) != record
        or (folder(row) / "Production.json").read_bytes() != raw
    ):
        raise ValueError("Session changed during comparison verification")
    inspect_actions(work)


def _baseline(work, report, first):
    edited = fingerprint(work)
    check_mixer_evidence(work, report, first, edited)
    if not first.is_relative_to(work.parent) or first.is_relative_to(
        media(report["selected"]).parent.parent
    ):
        raise ValueError("Use the session baseline outside the production output")
    return edited


def acceptance_preflight(working: str, job: str, baseline: str = "") -> dict:
    """Before inviting a listener, verify the saved Edit.band, pass job and baseline (default session Baseline.wav). Temporarily render matched audio locally. No vote, registration, approval or live attestation."""
    work, record, row, report, selected, raw = _session(working, job)
    first = media(baseline or work.parent / "Baseline.wav")
    edited = _baseline(work, report, first)
    expected = [digest(first), report["selected_sha256"]]
    sources = [first, selected]
    root, specs = _pair_specs(sources)
    with tempfile.TemporaryDirectory(dir=root, prefix="LGMS-Preflight-") as tmp:
        _, levels, decoded = _render_pair(Path(tmp), sources, specs, [0, 1])
    gap = abs(levels["A"]["lufs"] - levels["B"]["lufs"])
    if not gap <= 0.2 or [digest(p) for p in sources] != expected:
        raise ValueError("Comparison changed during preflight or failed level matching")
    _recheck(work, record, row, raw, edited)
    with database() as db:
        schema(db)
        rows = db.execute(
            "SELECT original,session,project_hash,candidate,notes FROM acceptance"
        ).fetchall()
    blockers = []
    if len(rows) >= 100:
        blockers.append("cohort_full")
    if any(
        r["original"] == record["source"]
        or r["session"] == str(work)
        or r["project_hash"] == record["sha256"]
        for r in rows
    ):
        blockers.append("project_already_registered")
    if any(
        r["candidate"] == expected[1]
        or set(decoded).intersection(
            json.loads(r["notes"]).get("evidence", {}).get("decoded", [])
        )
        for r in rows
    ):
        blockers.append("audio_already_registered")
    linked = "arrangement" in report or "mixer" in report
    return {
        "job": row["id"],
        "technical_checks_passed": True,
        "cohort_blockers": blockers,
        "measured_gap_lu": gap,
        "baseline_binding": "project_export"
        if linked
        else "owner_confirmation_required",
        "comparison_tool": None
        if blockers
        else "mixer_comparison"
        if linked
        else "blind_compare",
        "live_operation_attested": False,
        "listener_verified": False,
        "release_approved": False,
    }


def proof(working, job, trial):
    work, record, row, report, selected, raw = _session(working, job)
    with database() as db:
        vote = db.execute("SELECT * FROM listening WHERE id=?", (trial,)).fetchone()
    if (
        not vote
        or vote["choice"] not in ("A", "B", "tie", "neither")
        or not (0 < vote["created"] <= vote["decided"] <= time.time())
    ):
        raise ValueError("No listening decision")
    evidence = json.loads(vote["evidence"])
    first, second = map(media, evidence["sources"])
    edited = _baseline(work, report, first)
    if second != selected or [digest(first), digest(second)] != evidence["sha"]:
        raise ValueError(
            "Use the session baseline first and the verified output second"
        )
    decoded = replay_pair(evidence)
    _recheck(work, record, row, raw, edited)
    # Pin the actual decision, ordering, source and preview evidence, even for a tie.
    ballot = hashlib.sha256(
        json.dumps(dict(vote), sort_keys=True, allow_nan=False).encode()
    ).hexdigest()
    with database() as db:
        current = db.execute("SELECT * FROM listening WHERE id=?", (trial,)).fetchone()
    if not current or dict(current) != dict(vote):
        raise ValueError("Decision changed during verification")
    return (
        record["source"],
        str(work),
        report["selected_sha256"],
        trial,
        record["sha256"],
        _summary(vote)["preferred"],
        edited,
        {"decoded": decoded, "ballot": ballot},
    )


def _listener_code(value):
    """Compare anonymous codes consistently across keyboards and imported records."""
    if not isinstance(value, str):
        return ""
    text = unicodedata.normalize("NFKC", value).casefold()
    return " ".join("".join(c for c in text if unicodedata.category(c) != "Cf").split())


def record(working, job, trial, listener, prompts, device):
    if platform.system() != "Darwin":
        raise ValueError("Live registration is limited to the local Mac")
    listener = _listener_code(listener)
    if not listener or type(prompts) is not int or prompts < 0 or not device.strip():
        raise ValueError(
            "Provide an anonymous listener code, prompt count and real playback device"
        )
    source, work, output, trial, sha, outcome, edited, evidence = proof(
        working, job, trial
    )
    notes = json.dumps(
        {"job": job, "device": device, "edited": edited, "evidence": evidence}
    )
    with database() as db:
        schema(db)
        if db.execute("SELECT count(*) FROM acceptance").fetchone()[0] >= 100:
            raise ValueError("Cohort full")
        for prior in db.execute("SELECT notes,listener FROM acceptance"):
            if _listener_code(prior["listener"]) == listener:
                raise sqlite3.IntegrityError("Listener code already enrolled")
            pinned = json.loads(prior["notes"]).get("evidence")
            if pinned and set(pinned["decoded"]).intersection(evidence["decoded"]):
                raise sqlite3.IntegrityError("Decoded audio already enrolled")
        db.execute(
            "INSERT INTO acceptance VALUES(?,?,?,?,?,?,?,?,?,?)",
            (
                source,
                work,
                output,
                trial,
                sha,
                listener,
                time.time(),
                prompts,
                outcome,
                notes,
            ),
        )


def acceptance_status() -> dict:
    """Recheck enrolled evidence. Human attestations are not independently authenticated."""
    with database() as db:
        schema(db)
        rows = db.execute("SELECT * FROM acceptance").fetchall()
    counts = {"first": 0, "second": 0, "tie": 0, "neither": 0}
    invalid = unattended = repeated = legacy = 0
    verified = []
    uses = Counter()
    problems = Counter()
    codes = Counter(_listener_code(row["listener"]) for row in rows)
    for row in rows:
        stage = "registration"
        try:
            notes = json.loads(row["notes"])
            if (
                not notes["device"].strip()
                or not _listener_code(row["listener"])
                or type(row["prompts"]) is not int
                or row["prompts"] < 0
            ):
                raise ValueError("Missing owner attestation")
            if codes[_listener_code(row["listener"])] > 1:
                stage = "repeated_listener_code"
                raise ValueError("Listener code repeated")
            expected = (
                row["original"],
                row["session"],
                row["candidate"],
                row["trial"],
                row["project_hash"],
                row["status"],
                notes["edited"],
            )
            stage = "session_or_replay"
            checked = proof(row["session"], notes["job"], row["trial"])
            stage = "changed_session"
            if checked[:-1] != expected:
                raise ValueError("Changed session")
            stage = "changed_ballot_or_audio"
            evidence = checked[-1]
            if "evidence" in notes and evidence != notes["evidence"]:
                raise ValueError("Changed listening evidence")
            if row["status"] not in counts:
                raise ValueError("Unknown listening decision")
            uses.update(evidence["decoded"])
            verified.append((row, evidence["decoded"], "evidence" not in notes))
        except (
            ValueError,
            KeyError,
            IndexError,
            TypeError,
            OSError,
            AttributeError,
            RuntimeError,
            subprocess.SubprocessError,
            wave.Error,
            EOFError,
            OverflowError,
        ):
            invalid += 1
            problems[stage] += 1
    # Withhold both sides of a collision, independent of registration order.
    for row, decoded, unpinned in verified:
        if any(uses[key] > 1 for key in decoded):
            invalid += 1
            repeated += 1
            problems["repeated_audio"] += 1
            continue
        legacy += int(unpinned)
        counts[row["status"]] += 1
        unattended += int(row["prompts"] == 0)
    return {
        "unverified_by_stage": dict(problems),
        "repeated_audio_sessions": repeated,
        "repeated_listener_sessions": problems["repeated_listener_code"],
        "legacy_unpinned_sessions": legacy,
        "registered": len(rows),
        "valid_sessions": sum(counts.values()),
        "unverified": invalid,
        "candidate_preferences": counts["second"],
        "baseline_preferences": counts["first"],
        "ties": counts["tie"],
        "neither": counts["neither"],
        "missing": max(0, 100 - len(rows)),
        "valid_sessions_needed": max(0, 100 - sum(counts.values())),
        "candidate_preferences_needed": max(0, 90 - counts["second"]),
        "prompted_sessions": sum(counts.values()) - unattended,
        "zero_prompt_sessions": unattended,
        "numeric_targets_met": len(rows) == unattended == 100
        and counts["second"] >= 90,
        "independence": "owner attestation only",
        "release_approved": False,
    }


if __name__ == "__main__":
    p = argparse.ArgumentParser(
        description="Owner-only registration of a real production session"
    )
    p.add_argument("--working", required=True)
    p.add_argument("--job", required=True)
    p.add_argument("--trial", required=True)
    p.add_argument("--listener", required=True, help="Anonymous unique listener code")
    p.add_argument("--prompts", required=True, type=int)
    p.add_argument("--device", required=True)
    p.add_argument(
        "--attest-real-independent-listening", action="store_true", required=True
    )
    args = p.parse_args()
    record(args.working, args.job, args.trial, args.listener, args.prompts, args.device)
    print(json.dumps(acceptance_status(), indent=2))
