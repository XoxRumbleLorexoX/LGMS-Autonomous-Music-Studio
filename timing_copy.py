"""Offline timing edits on a fresh, verified GarageBand duplicate."""

import json
from datetime import UTC, datetime
from pathlib import Path

from editable import DATA, _other_files, _render, _write_candidate
from inspection import _read_saved
from projects import fingerprint, local, session_identity, snapshot
from roundtrip import writer_lock
from timing_alternative import _plan


def _candidate(package, region, grid, strength):
    if type(region) is not int or region < 1:
        raise ValueError("Region numbers start at one")
    data = _read_saved(str(package), False, region)
    notes, details = _plan(data, grid, strength)
    if not details["moves"]:
        raise ValueError("No eligible timing changes")
    raw, placement = _render(package, region, {}, timing=notes)
    if len(raw) != (package / DATA).stat().st_size:
        raise ValueError("Unexpected timing project size")
    return raw, {**data, "notes": notes}, {
        "region": region, "grid": grid, "strength": strength,
        "track": placement["slots"][0]["track"],
        "region_start_tick": placement["tick"], **details,
    }


def _verify(work, raw, expected, details):
    identity = session_identity(str(work))
    backup = work.parent / "Backup.band"
    if (identity["working_sha256"] == identity["source_sha256"]
            or (work / DATA).read_bytes() != raw
            or _other_files(work) != _other_files(backup)
            or _read_saved(str(work), False, details["region"]) != expected
            or session_identity(str(work)) != identity):
        raise ValueError("Timing copy failed package or MIDI verification")
    return {**identity, **details, "offline_verified": True, "garageband_verified": False}


def region_timing_copy(project: str, region: int, grid: str = "sixteenth",
                       strength: int = 50) -> dict:
    """Experimental offline timing adjustment on a new Edit.band only. Use a saved,
    closed disposable project, 1-based MIDI region, sixteenth or triplet grid and
    1–100 percent strength. No live GarageBand verification. No controllers or bends.
    """
    with writer_lock():
        source = local(project)
        # Preflight before copying recordings. Bind the plan to the exact source.
        before = fingerprint(source)
        raw, expected, details = _candidate(source, region, grid, strength)
        if fingerprint(source) != before:
            raise ValueError("Timing source changed during preflight")
        session = snapshot(str(source))
        if session["sha256"] != before:
            raise ValueError("Timing source changed during snapshot")
        work = Path(session["working"])
        _write_candidate(work, raw)
        evidence = _verify(work, raw, expected, details)
        path = work.parent / "TimingCopy.json"
        with path.open("x") as stream:
            json.dump({"created": datetime.now(UTC).isoformat(), **evidence}, stream, indent=2)
        return {**session, **evidence, "report": str(path)}


def verify_timing_copy(working: str) -> dict:
    """Recompute the timing edit from Backup.band and compare Edit.band and the
    saved report. Run before further edits. No GarageBand access or project writes.
    """
    work = local(working)
    identity = session_identity(str(work))
    path = work.parent / "TimingCopy.json"
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 131072:
        raise ValueError("Missing or unsafe timing report")
    saved = path.read_bytes()
    evidence = json.loads(saved)
    if not isinstance(evidence, dict) or not isinstance(evidence.pop("created", None), str):
        raise ValueError("Invalid timing report")
    raw, expected, details = _candidate(work.parent / "Backup.band", evidence.get("region"),
                                        evidence.get("grid"), evidence.get("strength"))
    checked = _verify(work, raw, expected, details)
    if (checked != evidence or path.read_bytes() != saved
            or session_identity(str(work)) != identity):
        raise ValueError("Timing report or session changed")
    return {**checked, "reproduced_from_backup": True}
