"""Build a new experimental .band arrangement using the bundled svedki writer."""

import asyncio
import json
import os
import shutil
import subprocess
import tempfile
from datetime import UTC, datetime
from pathlib import Path

from accompaniment import FEELS, arpeggio_spans, harmony, parts_for
from bounce import digest
from inspection import _read_saved, stage_reader
from jobs import enqueue_revision, queue_health
from projects import fingerprint, local, require_saved, snapshot, verify_session
from roundtrip import decode, writer_lock

DATA = Path("Alternatives/000/ProjectData")


def _other_files(package):
    return {
        p.relative_to(package): digest(p)
        for p in package.rglob("*")
        if p.is_file() and p.relative_to(package) != DATA
    }


def _render(work, region, parts, *, timing=None):
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        node = stage_reader(base)
        (base / "write.mjs").write_bytes(
            Path(__file__).with_name("write_parts.mjs").read_bytes()
        )
        (base / "plan.json").write_text(json.dumps({"region": region, "layers": parts, "timing": timing}))
        with (work / DATA).open("rb") as stream:
            run = subprocess.run(
                [node, "--experimental-strip-types", "--no-warnings", "write.mjs"],
                check=False,
                cwd=base,
                stdin=stream,
                capture_output=True,
                timeout=30,
            )
        if run.returncode == 3:
            raise ValueError(run.stderr.decode()[:240])
        if run.returncode:
            raise ValueError("Unsupported saved project or writer failure")
        return (base / "candidate.bin").read_bytes(), json.loads(run.stdout)


def _write_candidate(work, raw):
    if verify_session(str(work))["changed"] or (work / DATA).stat().st_nlink != 1:
        raise ValueError("New editing copy changed during preparation")
    with tempfile.NamedTemporaryFile(dir=work.parent, delete=False) as staged:
        staged.write(raw)
        staged.flush()
        os.fsync(staged.fileno())
    os.replace(staged.name, work / DATA)
    if (work / DATA).read_bytes() != raw:
        raise ValueError("Written project differs from the checked output")


def arrangement_copy(
    project: str, region: int, parts: list[str], feel: str = "sparse",
    allow_arpeggios: bool = False,
) -> dict:
    """Experimental offline edit for a saved, closed disposable 4/4 project. Writes ONLY a fresh Edit.band. Supply 1-based chord region and prepared named slots Bass, Pluck or Drums. Use sparse, driving or swing. Set allow_arpeggios for repeated four-note figures. No live GarageBand validation."""
    with writer_lock():
        return _build(project, region, parts, feel, allow_arpeggios=allow_arpeggios)


def _validate(region, parts, feel):
    if (
        region < 1
        or not parts
        or len(set(parts)) != len(parts)
        or set(parts) - {"Bass", "Drums", "Pluck"}
        or feel not in FEELS
    ):
        raise ValueError(
            "Choose a chord region, distinct Bass, Pluck or Drums slots and sparse, driving or swing feel"
        )


def _plan(work, region, parts, feel, allow_arpeggios):
    data = _read_saved(str(work), False, region)
    chart = harmony(data, allow_arpeggios)
    layers = parts_for(chart, feel)
    if set(parts) - layers.keys():
        raise ValueError("Source does not support every requested part")
    notes = {
        part: [
            {
                "tick": round(n["start"] * 960),
                "length": round(n["duration"] * 960),
                "pitch": n["pitch"],
                "velocity": n["velocity"],
            }
            for n in layers[part]
        ]
        for part in parts
    }
    raw, details = _render(work, region, notes)
    details["arpeggios"] = arpeggio_spans(chart)
    return notes, raw, details


def arrangement_preflight(
    project: str, region: int, parts: list[str], feel: str = "sparse",
    allow_arpeggios: bool = False,
) -> dict:
    """Check a saved disposable .band for prepared LGMS slots. Try sparse, driving or swing in temporary storage. Set allow_arpeggios for repeated four-note figures. No package edits, snapshots or GarageBand calls."""
    _validate(region, parts, feel)
    work = local(project)
    before = fingerprint(work)
    _, raw, details = _plan(work, region, parts, feel, allow_arpeggios)
    if fingerprint(work) != before:
        raise ValueError("Source changed during preflight")
    return {
        "source_sha256": before,
        "candidate_bytes": len(raw),
        "arpeggios": details["arpeggios"],
        "slots": details["slots"],
        "tick": details["tick"],
        "offline_compatible": True,
        "garageband_verified": False,
    }


def _build(project, region, parts, feel, bind=None, allow_arpeggios=False):
    _validate(region, parts, feel)
    session = snapshot(project)
    work = Path(session["working"])
    if bind is not None:
        bind(work)
    backup = Path(session["backup"])
    notes, raw, details = _plan(work, region, parts, feel, allow_arpeggios)
    _write_candidate(work, raw)
    result = _verify(work, backup, region, notes, details)
    evidence = {
        "created": datetime.now(UTC).isoformat(),
        "source_sha256": session["sha256"],
        "chord_region": region,
        "allow_arpeggios": allow_arpeggios,
        "feel": feel,
        **details,
        **result,
    }
    path = work.parent / "ArrangementCopy.json"
    with path.open("x") as report:
        json.dump(evidence, report, indent=2)
    return {**session, **evidence, "report": str(path)}


def _verify(work, backup, region, notes, details):
    before = fingerprint(work)
    if not verify_session(str(work))["changed"] or _other_files(work) != _other_files(
        backup
    ):
        raise ValueError("Package check failed")
    if _read_saved(str(work), False, region) != _read_saved(str(backup), False, region):
        raise ValueError("Source chords changed")
    if {s["part"] for s in details["slots"]} != set(notes):
        raise ValueError("Unexpected saved layers")
    for slot in details["slots"]:
        saved = _read_saved(str(work), False, slot["region"])
        expected = sorted(
            [{**n, "channel": slot["channel"]} for n in notes[slot["part"]]],
            key=lambda n: (n["tick"], n["pitch"]),
        )
        if saved["notes"] != expected:
            raise ValueError("Saved note mismatch")
    if fingerprint(work) != before:
        raise ValueError("Copy changed during readback")
    verify_session(str(work))
    return {
        "working_sha256": before,
        "offline_verified": True,
        "garageband_verified": False,
        "release_approved": False,
    }


async def arrangement_pass(
    project, region, parts, feel, target, config, front, dispatch, bind=None, frozen_preferences=None,
    allow_arpeggios=False,
):
    """Caller holds the single-writer lock throughout the two disposable exports."""
    required = {
        "gb_open_project",
        "gb_close_project",
        "gb_save_project",
        "gb_export_song",
    }
    if not required.issubset(config.get("visualfart", {}).get("allowed_tools", [])):
        raise ValueError("Missing project permissions")
    if not -30 <= target <= -10 or not all(
        shutil.which(p) for p in ("node", "ffprobe", "ffmpeg")
    ):
        raise ValueError("Check the LUFS target, Node and FFmpeg installation")

    async def ready():
        if (await asyncio.to_thread(queue_health))["emergency_stop"] is not False:
            raise RuntimeError("Queue stopped or unavailable")

    await ready()
    if await asyncio.to_thread(front) is not None:
        raise ValueError("Save and close open projects first")
    built = await asyncio.to_thread(_build, project, region, parts, feel, bind, allow_arpeggios)
    work = Path(built["working"])
    root = work.parent
    journal = root / "ArrangementPass.jsonl"

    def mark(stage, **details):
        with journal.open("a") as f:
            print(
                json.dumps(
                    {"at": datetime.now(UTC).isoformat(), "stage": stage, **details}
                ),
                file=f,
                flush=True,
            )
            os.fsync(f.fileno())

    async def call(copy, tool, args=None):
        await ready()
        label = "arranged" if copy == work else "baseline"
        mark("requested", copy=label, tool=tool)
        result = await dispatch("visualfart", tool, args or {}, str(copy))
        if result.get("isError"):
            raise RuntimeError("Unconfirmed " + tool)
        mark("returned", copy=label, tool=tool)
        return result

    async def export(copy, name):
        await asyncio.to_thread(require_saved, copy)
        answer = await call(copy, "gb_export_song", {"format": "aiff"})
        src = Path(answer["confirmed_export"])
        if src.parent != copy.parent or src.resolve() != src:
            raise ValueError("Unexpected export path")
        out = root / (name + ".wav")
        info = await asyncio.to_thread(decode, src, out)
        sha = await asyncio.to_thread(digest, out)
        await asyncio.to_thread(require_saved, copy)
        mark(name, sha256=sha, **info)
        return out, sha, info

    try:
        baseline_session = await asyncio.to_thread(snapshot, project)
        if baseline_session["sha256"] != built["source_sha256"]:
            raise RuntimeError("Source changed before baseline")
        control = Path(baseline_session["working"])
        mark("copies_verified", baseline=str(control), arranged=str(work))
        await call(control, "gb_open_project")
        original, initial, fmt = await export(control, "Baseline")
        await call(control, "gb_close_project")
        if (await asyncio.to_thread(verify_session, str(control)))["changed"]:
            raise RuntimeError("Baseline project changed")

        async def unchanged():
            await asyncio.to_thread(verify_session, str(work))
            if await asyncio.to_thread(fingerprint, work) != built["working_sha256"]:
                raise RuntimeError("Arranged project changed")

        await unchanged()
        await call(work, "gb_open_project")
        await asyncio.to_thread(require_saved, work)
        await call(work, "gb_save_project")
        await asyncio.to_thread(require_saved, work)
        await call(work, "gb_close_project")
        await unchanged()
        await call(work, "gb_open_project")
        await asyncio.to_thread(require_saved, work)
        await unchanged()
        edited, final, after = await export(work, "Edited")
        if initial == final or fmt != after:
            raise RuntimeError("Identical audio or incompatible export formats")
        await unchanged()
        await ready()
        evidence = {
            key: built[key]
            for key in (
                "working_sha256",
                "source_sha256",
                "slots",
                "feel",
                "chord_region",
                "allow_arpeggios",
                "arpeggios",
                "tick",
            )
        }
        queued = await asyncio.to_thread(
            enqueue_revision,
            edited,
            original,
            final,
            initial,
            target,
            "arrangement",
            evidence,
            frozen_preferences,
        )
        mark("queued", job=queued["job"])
        return {
            **built,
            **queued,
            "baseline": str(original),
            "edited": str(edited),
            "journal": str(journal),
            "queue": await asyncio.to_thread(queue_health),
            "reopened_and_exported": True,
        }
    except Exception as exc:
        mark("inspect_before_retry", failure=type(exc).__name__)
        raise RuntimeError(
            f"{exc}. Inspect {journal} before retrying. No automatic replay."
        ) from exc


def verify_arrangement_copy(working: str) -> dict:
    """Rebuild expected slot edits in temporary storage from the saved backup and compare them to Edit.band. This checks saved data only."""
    work = local(working)
    if not verify_session(str(work))["changed"]:
        raise ValueError("Expected an arranged working copy")
    report = work.parent / "ArrangementCopy.json"
    if report.is_symlink() or not report.is_file() or report.stat().st_size > 65536:
        raise ValueError("Missing arrangement evidence")
    raw = report.read_bytes()
    evidence = json.loads(raw)
    backup = work.parent / "Backup.band"
    if (
        fingerprint(backup) != evidence["source_sha256"]
        or fingerprint(work) != evidence["working_sha256"]
    ):
        raise ValueError("Saved project changed since arrangement")
    parts = [s["part"] for s in evidence["slots"]]
    region = evidence["chord_region"]
    feel = evidence["feel"]
    _validate(region, parts, feel)
    enabled = evidence.get("allow_arpeggios", False)
    if type(enabled) is not bool:
        raise ValueError("Invalid arrangement option")
    notes, candidate, details = _plan(backup, region, parts, feel, enabled)
    if (
        (work / DATA).read_bytes() != candidate
        or details["arpeggios"] != evidence.get("arpeggios", [])
        or details["slots"] != evidence["slots"]
        or details["tick"] != evidence["tick"]
    ):
        raise ValueError("Cannot reproduce saved arrangement")
    result = _verify(work, backup, region, notes, details)
    if (
        result["working_sha256"] != evidence["working_sha256"]
        or raw != report.read_bytes()
    ):
        raise ValueError("Session changed during readback")
    return {**result, **details, "reproduced_from_backup": True}
