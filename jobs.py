"""Persistent local review queue. Only the owner-started worker processes jobs."""

import argparse
import fcntl
import hashlib
import json
import os
import shutil
import signal
import sqlite3
import subprocess
import sys
import threading
import time
import uuid
import wave
from contextlib import contextmanager
from pathlib import Path

import balance_queue
import submissions
from bounce import digest, inspect_audio
from input_copies import ROLES, verify_inputs
from projects import media, session_identity
from revision_guard import checkpoint_origin, parent_files

# Damaged media and unavailable decoders must not stop unrelated queue entries.
VERIFY_ERRORS = (
    OSError,
    ValueError,
    KeyError,
    TypeError,
    IndexError,
    EOFError,
    wave.Error,
    subprocess.SubprocessError,
    RuntimeError,
    OverflowError,
)


def state_dir(*, create=True):
    audio_root = (
        Path(os.environ.get("LGMS_AUDIO_ROOT", "~/Music")).expanduser().resolve()
    )
    key = hashlib.sha256(os.fsencode(audio_root)).hexdigest()[:24]
    root = Path.home() / "Library/Application Support/LGMS/Queues" / key
    if create:
        root.mkdir(parents=True, mode=0o700, exist_ok=True)
    return root


@contextmanager
def database():
    db = sqlite3.connect(state_dir() / "reviews.sqlite", timeout=10)
    db.row_factory = sqlite3.Row
    try:
        with db:
            db.execute("""CREATE TABLE IF NOT EXISTS jobs(
                id TEXT PRIMARY KEY, source TEXT, sha TEXT, target REAL, state TEXT,
                stage TEXT, attempts INTEGER DEFAULT 0, detail TEXT DEFAULT '')""")
            db.execute("""CREATE TABLE IF NOT EXISTS history(
                job TEXT, at REAL, state TEXT, stage TEXT, detail TEXT)""")
            db.execute(
                """CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value INTEGER)"""
            )
            db.execute("""CREATE TABLE IF NOT EXISTS preferences(
                key TEXT PRIMARY KEY, value TEXT, updated REAL)""")
            db.execute("""CREATE TABLE IF NOT EXISTS listening(
                id TEXT PRIMARY KEY, evidence TEXT NOT NULL, created REAL,
                choice TEXT, reason TEXT, decided REAL)""")
            db.execute("""CREATE TABLE IF NOT EXISTS preference_receipts(
                trial TEXT PRIMARY KEY REFERENCES listening(id), sha TEXT NOT NULL)""")
            db.execute("""CREATE TABLE IF NOT EXISTS productions(
                job TEXT PRIMARY KEY REFERENCES jobs(id), spec TEXT NOT NULL)""")
            db.execute("""CREATE TABLE IF NOT EXISTS delivery_checkpoints(
                job TEXT PRIMARY KEY REFERENCES jobs(id), payload TEXT NOT NULL)""")
            db.execute("""CREATE TABLE IF NOT EXISTS early_retries(
                job TEXT PRIMARY KEY REFERENCES jobs(id), sha TEXT NOT NULL,
                source TEXT NOT NULL, target REAL NOT NULL)""")
            db.execute("""CREATE TABLE IF NOT EXISTS output_hashes(
                job TEXT PRIMARY KEY REFERENCES jobs(id),attempt INTEGER NOT NULL,
                sha TEXT)""")
            balance_queue.schema(db)
            submissions.schema(db)
            db.execute("BEGIN IMMEDIATE")
            yield db
    finally:
        db.close()


def stopped(db):
    return bool(
        db.execute("SELECT 1 FROM settings WHERE key='stop' AND value=1").fetchone()
    )


def get(db, job):
    row = db.execute("SELECT * FROM jobs WHERE id=?", (job,)).fetchone()
    if row is None:
        raise ValueError("Unknown job")
    return row


def mark(db, job, state, stage, detail=""):
    if state in ("failed", "cancelled", "interrupted"):
        db.execute(
            "UPDATE balance_tasks SET state='cancelled',reason=? WHERE parent=? AND state IN ('pending','paused')",
            ("Baseline " + state, job),
        )
    db.execute(
        "UPDATE jobs SET state=?,stage=?,detail=? WHERE id=?",
        (state, stage, detail, job),
    )
    db.execute(
        "INSERT INTO history VALUES(?,?,?,?,?)",
        (job, time.time(), state, stage, detail),
    )


def folder(row):
    prefix = "LGMS-Pass-" if row["sha"].startswith("pass:") else "LGMS-Review-"
    suffix = "-recovered" if row["attempts"] > 1 else ""
    base = (
        media(".")
        if row["sha"].startswith(("pass:stems:", "pass:transition:"))
        else Path(row["source"]).parent
    )
    return base / (prefix + row["id"] + suffix)


def production_spec(row):
    if not row["sha"].startswith("pass:"):
        return None
    with database() as db:
        stored = db.execute(
            "SELECT spec FROM productions WHERE job=?", (row["id"],)
        ).fetchone()
    prefix = next(
        (p for p in ("pass:stems:", "pass:transition:") if row["sha"].startswith(p)),
        "pass:",
    )
    if (
        stored is None
        or prefix + hashlib.sha256(stored[0].encode()).hexdigest() != row["sha"]
    ):
        raise ValueError("Missing or changed production instructions")
    spec = json.loads(stored[0])
    if ("transition_revision" in spec.get("preferences", {})) != (
        prefix == "pass:transition:"
    ):
        raise ValueError("Changed transition job identity")
    if ("stem_bundle" in spec) != (prefix == "pass:stems:"):
        raise ValueError("Changed stem job identity")
    if spec["paths"]["source"] != row["source"] or spec["target"] != row["target"]:
        raise ValueError("Changed job")
    return spec


def review_dir(row):
    root = folder(row)
    return root / "Review" if row["sha"].startswith("pass:") else root


def studio_preferences() -> dict:
    """Return locally saved musical preferences for the current audio root."""
    with database() as db:
        return {
            r["key"]: json.loads(r["value"])
            for r in db.execute("SELECT * FROM preferences")
        }


def save_preference(key: str, value: str) -> dict:
    """Remember an explicit musical preference locally. Set vocal_chain to dry, adaptive or learn only on request. Empty clears."""
    if (
        key not in {"instruments", "style", "avoid", "target_lufs", "vocal_chain"}
        or len(value) > 500
    ):
        raise ValueError(
            "Use instruments, style, avoid, vocal_chain or target_lufs, under 501 characters"
        )
    saved = value.strip()
    if saved and key == "vocal_chain" and saved not in ("adaptive", "dry", "learn"):
        raise ValueError("Use adaptive, dry or learn")
    if saved and key == "target_lufs":
        saved = float(saved)
        if not -30 <= saved <= -10:
            raise ValueError("Target must be -30 to -10 LUFS")
    with database() as db:
        if saved:
            db.execute(
                "INSERT OR REPLACE INTO preferences VALUES(?,?,?)",
                (key, json.dumps(saved), time.time()),
            )
        else:
            db.execute("DELETE FROM preferences WHERE key=?", (key,))
    return {"key": key, "stored": bool(saved)}


def review_decision(job: str, decision: str, reason: str) -> dict:
    """Log an explicit listening decision for a verified review. Does not permit release."""
    if (
        decision not in {"prefer_A", "prefer_B", "reject_both"}
        or not 1 <= len(reason.strip()) <= 500
    ):
        raise ValueError("Choose prefer_A, prefer_B or reject_both with a short reason")
    with database() as db:
        row = get(db, job)
    if row["state"] != "complete":
        raise ValueError("Review must be complete")
    verify_output(row)
    with database() as db:
        db.execute(
            "INSERT INTO history VALUES(?,?,?,?,?)",
            (job, time.time(), "listening", decision, reason.strip()),
        )
    return {"job": job, "decision": decision, "release_approved": False}


def enqueue_review(
    source: str, target_lufs: float | None = None, request_id: str = ""
) -> dict:
    """Queue one local PCM WAV or AIFF for an owner-started worker. No recording or DAW actions. Reuse request_id only for an exact retry."""
    with submissions.submission("enqueue_review", locals()) as (request, prior):
        if prior is not None:
            return prior
        if target_lufs is None:
            target_lufs = studio_preferences().get("target_lufs", -16)
        path = media(source)
        if not -30 <= target_lufs <= -10:
            raise ValueError("Invalid target")
        inspect_audio(path)
        return _enqueue(path, digest(path), target_lufs, request=request)


def enqueue_production(
    source: str,
    reference: str = "",
    vocal: str = "",
    target_lufs: float | None = None,
    vocal_chain: str = "",
    guide: str = "",
    harmony: dict | None = None,
    expected_session_sha256: str = "",
    auto_balance: list[int] | None = None,
    learn_balance: bool = False,
    request_id: str = "",
    learn_mastering: bool = False,
) -> dict:
    """Queue a local WAV or MixSession.json for production. Set learn_mastering to freeze blind preferences now and retain the premaster for disfavoured dynamics. Reuse request_id only for an exact retry, including after cancellation. For a session, auto_balance=[lead_track, backing_track, ...] authorises up to one section automation trial per listed backing on copies using distinct one-based tracks. Optional learn_balance uses verified local preferences to limit the cut. Follow review_status.auto_balance for the child. Sessions include editable stems and support expected_session_sha256 and optional reference, without additional vocal inputs. An aligned isolated guide enables review and separate adaptive pitch and timing alternatives, never part of the mix. Use vocal_chain dry, adaptive or learn only for isolated vocals. Optional harmony takes key, bpm and direction above or below for a separate MIDI and synthetic preview."""
    arguments = locals().copy()
    if not learn_mastering:
        # Keep the signature of earlier submissions unchanged.
        arguments.pop("learn_mastering")
    with submissions.submission("enqueue_production", arguments) as (request, prior):
        if prior is not None:
            return prior
        return _queue_production(
            source,
            reference,
            vocal,
            target_lufs,
            vocal_chain,
            guide,
            harmony,
            expected_session_sha256,
            request=request,
            auto_balance=auto_balance,
            learn_balance=learn_balance,
            learn_mastering=learn_mastering,
        )


def _queue_production(
    source,
    reference,
    vocal,
    target_lufs,
    vocal_chain,
    guide,
    harmony,
    expected_session_sha256,
    *,
    revision=None,
    frozen_preferences=None,
    room_origin=None,
    request=None,
    preparation=None,
    auto_balance=None,
    learn_balance=False,
    learn_mastering=False,
):
    from vocal_harmony import harmony_request

    bundle = None
    if Path(source).name == "MixSession.json":
        from stem_session import pin_bundle

        if vocal or guide or vocal_chain or harmony is not None:
            raise ValueError(
                "Stem sessions already contain the mix. Omit separate vocal controls"
            )
        source, bundle = pin_bundle(source, expected_session_sha256)
    elif expected_session_sha256:
        raise ValueError("Supply MixSession.json for a pinned session")
    if auto_balance is not None and (
        not bundle
        or (revision and not revision.get("automatic"))
        or not isinstance(auto_balance, list)
        or not 2 <= len(auto_balance) <= len(bundle["tracks"])
        or any(
            type(i) is not int or not 1 <= i <= len(bundle["tracks"])
            for i in auto_balance
        )
        or len(set(auto_balance)) != len(auto_balance)
    ):
        raise ValueError(
            "Use a stem session and distinct one-based lead and backing track numbers"
        )
    harmony = harmony_request(vocal, harmony)
    from listening import freeze_policy

    if guide and not vocal:
        raise ValueError("A guide requires a separate isolated vocal")
    prefs = (
        studio_preferences()
        if frozen_preferences is None
        else frozen_preferences.copy()
    )
    if learn_mastering:
        from listening import freeze_mastering

        prefs = freeze_mastering(prefs)
    if learn_balance:
        if not auto_balance or not bundle:
            raise ValueError("Use learn_balance with an auto_balance stem session")
        from balance_learning import policy

        prefs["balance_policy"] = policy(
            prefs.get("style", ""), bundle["tracks"].values()
        )
    if revision:
        prefs["stem_revision"] = revision
    if vocal:
        prefs = freeze_policy(prefs, vocal_chain)
    elif vocal_chain:
        raise ValueError("vocal_chain requires isolated vocal")
    target = target_lufs if target_lufs is not None else prefs.get("target_lufs", -16)
    if not source or not -30 <= target <= -10:
        raise ValueError("Supply a WAV source and valid loudness target")
    paths = {
        k: str(media(v))
        for k, v in (
            ("source", source),
            ("reference", reference),
            ("guide", guide),
            ("vocal", vocal),
        )
        if v
    }
    files = [Path(v) for v in paths.values()]
    if len({(p.stat().st_dev, p.stat().st_ino) for p in files}) != len(files):
        raise ValueError("Choose distinct sources")
    specs = {key: inspect_audio(Path(path)) for key, path in paths.items()}
    if any(
        s["format"] != "wav"
        or s["rate"] < 16000
        or s["channels"] * s["frames"] > 32_000_000
        for s in specs.values()
    ):
        raise ValueError("Use compatible WAV files up to 32 million channel samples")
    if guide and any(
        specs["source"][k] != specs["guide"][k] for k in ("frames", "rate")
    ):
        raise ValueError("Align guide before submission")
    if vocal and any(
        specs["source"][k] != specs["vocal"][k] for k in ("frames", "rate")
    ):
        raise ValueError("Align backing and vocal before submission")
    hashes = {k: digest(Path(v)) for k, v in paths.items()}
    if (
        revision
        and revision.get("automatic")
        and hashes.get("reference") != revision["reference_sha256"]
    ):
        raise ValueError("Reference changed since baseline submission")
    if bundle and hashes["source"] != bundle["mix_sha256"]:
        raise ValueError("Session mix changed during submission")
    data = json.dumps(
        {
            "paths": paths,
            "whole_mix": "vocal" in paths,
            **({"harmony": harmony} if harmony else {}),
            **({"stem_bundle": bundle} if bundle else {}),
            **({"auto_balance": auto_balance} if auto_balance else {}),
            **({"room_origin": room_origin} if room_origin else {}),
            "report_version": 18,
            "delivery_inventory": True,
            "hashes": hashes,
            "target": float(target),
            "preferences": prefs,
        },
        sort_keys=True,
    )
    prefix = "pass:stems:" if bundle else "pass:"
    return _enqueue(
        files[0],
        prefix + hashlib.sha256(data.encode()).hexdigest(),
        target,
        data,
        request=request,
        preparation=preparation,
        reuse_completed=bool(revision or auto_balance),
        auto_balance=auto_balance,
        parent=revision["parent_job"]
        if revision and revision.get("automatic")
        else None,
    )


def enqueue_stem_revision(
    job: str, edits: list[dict], retry_terminal: bool = False
) -> dict:
    """Render an edited copy of a completed job's stem session and queue a comparison to its retained audio. Use mix_stems edits. Stop after two consecutive technical holds. Use retry_terminal only to restart cancelled, failed or interrupted requests. No release approval."""
    if not edits:
        raise ValueError("Supply a stem edit")
    return _stem_revision(job, edits, retry_terminal=retry_terminal)


def stem_balance_review(
    job: str,
    lead_track: int,
    backing_track: int,
    enqueue: bool = False,
    retry_terminal: bool = False,
    section_automation: bool = False,
) -> dict:
    """Check sustained presence-band competition between two one-based tracks in a completed stem job. Set section_automation for local 50 ms ramps instead of full-track trim. Set enqueue to try the edit on a copy. Use retry_terminal only to restart cancelled, failed or interrupted requests. Requires listening."""
    return _stem_revision(
        job,
        None,
        (lead_track, backing_track),
        enqueue,
        retry_terminal,
        section_automation,
    )


def _stem_revision(
    job,
    edits,
    pair=None,
    enqueue=False,
    retry_terminal=False,
    section_automation=False,
    automatic=False,
):
    with database() as db:
        row = get(db, job)
        if stopped(db):
            raise ValueError("Worker stopped locally")
    spec = production_spec(row)
    if not spec or row["state"] != "complete":
        raise ValueError("Choose a completed production")
    result = review_result(job)
    receipt = result.get("delivery", {})
    if not receipt.get("stem_session"):
        raise ValueError("The production has no editable stem session")
    previous = result.get("stem_revision", {})
    holds = (
        previous.get("prior_holds", 0) + 1
        if previous and result["revision_check"]["keep_parent"]
        else 0
    )
    if holds >= 2:
        if automatic:
            return {"status": "skipped", "reason": "Two consecutive technical holds"}
        raise ValueError(
            "Two consecutive technical holds. Review the retained mix before starting another chain"
        )
    root = folder(row)
    parent = media(root / receipt["retained"])
    sha = digest(parent)
    if sha != result["playback"]["source_sha256"]:
        raise ValueError("Retained mix changed")
    base_job = previous["base_job"] if holds else job
    if holds and not receipt.get("previous_premaster"):
        base = review_result(base_job)
        if base["playback"]["source_sha256"] != sha:
            raise ValueError("Earlier retained balance changed")
        receipt = base["delivery"]
        root = Path(base["report"]).parent
    saved_parent = parent_files(root, receipt)
    session = Path(saved_parent["parent_session"])
    advice = None
    if pair:
        from stem_advice import diagnose, strongest_overlap

        if automatic:
            if (
                list(pair) != spec.get("auto_balance")
                or not section_automation
                or not enqueue
            ):
                raise ValueError("Unexpected automatic balance request")

            def checkpoint():
                with database() as db:
                    _heartbeat(db)
                    current = db.execute(
                        "SELECT state FROM balance_tasks WHERE parent=?", (job,)
                    ).fetchone()
                    if stopped(db) or not current or current["state"] != "pending":
                        raise ValueError("Balance task no longer pending")

            advice = strongest_overlap(
                session,
                receipt["stem_session_sha256"],
                pair,
                checkpoint,
                spec["preferences"].get("balance_policy"),
            )
            checkpoint()
        else:
            advice = diagnose(
                session,
                receipt["stem_session_sha256"],
                *pair,
                section_automation=section_automation,
            )
        if previous.get("balance_review") and previous["balance_review"][
            "tracks"
        ] == list(pair):
            advice.update(
                status="skipped",
                reason="Review the previous trim before repeating",
                edits=[],
            )
        if not enqueue or not advice["edits"]:
            return advice
        edits = advice["edits"]
    origin = {
        **saved_parent,
        "parent_job": job,
        "parent_mix": str(parent),
        "parent_sha256": sha,
        "base_job": base_job,
        "prior_holds": holds,
        "edits": edits,
    }
    # Carry the earliest available baseline in every delivery. Older chains
    # without this field start at their last archived parent.
    if previous:
        origin["chain_job"] = previous.get("chain_job", previous["parent_job"])
        origin["chain_sha256"] = previous.get("chain_sha256", previous["parent_sha256"])
        if origin["chain_sha256"] != sha:
            name = "Baseline.wav" if previous.get("chain_source") else "Parent.wav"
            origin["chain_source"] = str(folder(row) / "Revision" / name)
    else:
        origin.update(chain_job=job, chain_sha256=sha)
    if automatic:
        origin["automatic"] = True
        origin["reference_sha256"] = spec["hashes"].get("reference")
        remaining = [track for track in pair if track != advice["tracks"][1]]
        if len(remaining) > 1:
            origin["remaining_tracks"] = remaining
    prefs = spec["preferences"].copy() if automatic else studio_preferences()
    prefs.pop("stem_revision", None)
    identity = json.dumps([origin, advice, prefs], sort_keys=True, allow_nan=False)
    request = hashlib.sha256(identity.encode()).hexdigest()
    origin["request_sha256"] = request
    # Serialize only competing submissions. Never hold a database transaction
    # while rendering, checking files or waiting on another process.
    with (state_dir() / f"stem-{request[:2]}.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        existing = _previous_stem_request(origin, retry_terminal)
        if existing:
            return existing
        return _submit_stem(row, spec, session, origin, advice, prefs)


def _previous_stem_request(origin, retry_terminal):
    from stem_session import pin_bundle

    with database() as db:
        if stopped(db):
            raise ValueError("Worker stopped locally")
        row = db.execute(
            """SELECT jobs.* FROM jobs JOIN productions ON jobs.id=productions.job
               WHERE jobs.sha LIKE 'pass:stems:%' AND instr(productions.spec, ?) > 0
               ORDER BY jobs.rowid DESC LIMIT 1""",
            (json.dumps({"request_sha256": origin["request_sha256"]})[1:-1],),
        ).fetchone()
    if row is None:
        return None
    spec = production_spec(row)
    saved = spec["preferences"]["stem_revision"]
    if any(saved[k] != v for k, v in origin.items()):
        raise ValueError("Stored stem request changed")
    state = row["state"]
    terminal = state in ("cancelled", "failed", "interrupted")
    if terminal and retry_terminal:
        return None
    session = Path(row["source"]).with_name("MixSession.json")
    if state == "complete":
        review_result(row["id"])
    elif not terminal:
        check_source(row)
        _, bundle = pin_bundle(session, spec["stem_bundle"]["session_sha256"])
        if bundle != spec["stem_bundle"]:
            raise ValueError("Queued stem bundle changed")
    return {
        "job": row["id"],
        "state": state,
        "existing": True,
        "stem_revision": saved,
        "session": str(session),
        "release_approved": False,
    }


def _submit_stem(row, spec, session, origin, advice, prefs):
    from reference_pair import geometry
    from stem_session import mix_stems

    parent = Path(origin["parent_mix"])
    version = mix_stems(
        session=str(session),
        edits=origin["edits"],
        expected_sha256=origin["parent_session_sha256"],
    )
    if geometry(parent) != geometry(Path(version["mix"])):
        raise ValueError("Preserve the channel count for a revision")
    if version["mix_sha256"] == json.loads(session.read_text())["mix_sha256"]:
        raise ValueError("Edits did not change the mix")
    if advice:
        from stem_advice import confirm

        origin["balance_review"] = confirm(advice, version)
    queued = _queue_production(
        version["session"],
        spec["paths"].get("reference", ""),
        "",
        row["target"],
        "",
        "",
        None,
        version["session_sha256"],
        revision=origin,
        frozen_preferences=prefs,
        auto_balance=origin.get("remaining_tracks"),
    )
    return {
        **queued,
        "stem_revision": origin,
        "session": version["session"],
        "release_approved": False,
    }


def _enqueue_transition_revision(row, spec, alternative, origin, ballot):
    if (
        spec.get("stem_bundle")
        or checkpoint_origin(spec["preferences"])
        or spec["hashes"]["source"] != origin["original_sha256"]
    ):
        raise ValueError("Requires an original WAV production")
    spec["paths"]["source"] = str(alternative)
    spec["hashes"]["source"] = origin["alternative_sha256"]
    spec["preferences"]["transition_revision"] = origin
    spec["report_version"] = 18
    spec["delivery_inventory"] = True
    for role, path in spec["paths"].items():
        if media(path) != Path(path) or digest(Path(path)) != spec["hashes"][role]:
            raise ValueError("Transition revision input changed")
    data = json.dumps(spec, sort_keys=True, allow_nan=False)
    result = _enqueue(
        alternative,
        "pass:transition:" + hashlib.sha256(data.encode()).hexdigest(),
        row["target"],
        data,
        reuse_completed=True,
        ballot=ballot,
    )
    return {**result, "transition_revision": origin, "release_approved": False}


def _enqueue_vocal_revision(row, alternative, origin, ballot):
    spec = production_spec(row)
    if (
        not spec
        or spec["preferences"].get("transition_revision")
        or "guide" not in spec["paths"]
        or spec.get("report_version", 0) < 9
    ):
        raise ValueError("Requires a guided vocal production")
    for key in ("paths", "hashes"):
        del spec[key]["guide"]
    spec["paths"]["vocal"] = str(alternative)
    spec["hashes"]["vocal"] = origin["alternative_sha256"]
    spec["report_version"] = 18
    spec["delivery_inventory"] = True
    spec["preferences"]["vocal_revision"] = origin
    for role, path in spec["paths"].items():
        if media(path) != Path(path) or digest(Path(path)) != spec["hashes"][role]:
            raise ValueError("Vocal revision input changed")
    data = json.dumps(spec, sort_keys=True)
    result = _enqueue(
        Path(row["source"]),
        "pass:" + hashlib.sha256(data.encode()).hexdigest(),
        row["target"],
        data,
        reuse_completed=True,
        ballot=ballot,
    )
    return {**result, "vocal_revision": origin, "release_approved": False}


def enqueue_mixer_revision(
    edited, baseline, final, initial, target, before, after, project_hash, source_hash,
    frozen_preferences=None,
):
    return enqueue_revision(
        edited,
        baseline,
        final,
        initial,
        target,
        "mixer",
        {
            "before": before,
            "after": after,
            "working_sha256": project_hash,
            "source_sha256": source_hash,
        },
        frozen_preferences,
    )


def enqueue_revision(edited, baseline, final, initial, target, kind, evidence, frozen_preferences=None):
    """Internal handoff of already decoded session WAVs, pinned to export-time hashes."""
    if kind not in ("mixer", "arrangement") or not -30 <= target <= -10:
        raise ValueError("Unsupported project revision")
    if (
        edited.name != "Edited.wav"
        or baseline != edited.with_name("Baseline.wav")
        or initial == final
    ):
        raise ValueError("Expected distinct session exports")
    identity = session_identity(edited.parent / "Edit.band")
    if identity["source_sha256"] == identity["working_sha256"] or any(
        identity[key] != evidence[key] for key in ("source_sha256", "working_sha256")
    ):
        raise ValueError("Project changed before queue handoff")
    paths = {"source": str(edited), "baseline": str(baseline)}
    hashes = {"source": final, "baseline": initial}
    for key, path in paths.items():
        if digest(media(path)) != hashes[key]:
            raise ValueError("Session export changed before queue handoff")
    data = json.dumps(
        {
            "paths": paths,
            "hashes": hashes,
            "whole_mix": True,
            "report_version": 3,
            "delivery_inventory": True,
            "target": float(target),
            "preferences": studio_preferences() if frozen_preferences is None else frozen_preferences,
            kind: evidence,
            "project_identity": identity,
            "archive_project": True,
        },
        sort_keys=True,
    )
    return _enqueue(
        edited, "pass:" + hashlib.sha256(data.encode()).hexdigest(), target, data
    )


def _enqueue(
    path,
    sha,
    target_lufs,
    spec=None,
    *,
    request=None,
    preparation=None,
    reuse_completed=False,
    auto_balance=None,
    parent=None,
    ballot=None,
):
    from project_stop import checkpoint as project_checkpoint

    with database() as db:
        project_checkpoint("queue handoff", db=db)
        if stopped(db):
            raise ValueError("Worker stopped locally")
        if ballot is not None:
            current = db.execute(
                "SELECT * FROM listening WHERE id=?", (ballot["id"],)
            ).fetchone()
            if not current or dict(current) != ballot:
                raise ValueError("Listening decision changed during replay")
        if sha.startswith("pass:transition:"):
            # Reconnecting after a lost reply must not resurrect a cancelled edit.
            previous = db.execute(
                "SELECT id FROM jobs WHERE source=? AND sha=? AND target=?",
                (str(path), sha, target_lufs),
            ).fetchone()
            if previous:
                return {"job": previous[0], "existing": True}
        existing = db.execute(
            """SELECT id FROM jobs WHERE source=? AND sha=? AND target=?
            AND (state IN ('queued','running','paused','pausing','cancelling') OR (? AND state='complete'))""",
            (str(path), sha, target_lufs, reuse_completed),
        ).fetchone()
        if existing:
            submissions.remember(db, request, existing[0], preparation)
            return {"job": existing[0], "existing": True}
        job = uuid.uuid4().hex
        db.execute(
            "INSERT INTO jobs(id,source,sha,target) VALUES(?,?,?,?)",
            (job, str(path), sha, target_lufs),
        )
        if spec is not None:
            db.execute("INSERT INTO productions VALUES(?,?)", (job, spec))
        db.execute("INSERT INTO output_hashes VALUES(?,0,NULL)", (job,))
        balance_queue.stage(db, job, auto_balance, parent)
        mark(db, job, "queued", "pending")
        submissions.remember(db, request, job, preparation)
        return {"job": job, "existing": False}


def queue_health():
    """Inspect an existing queue without creating files or exposing job identifiers."""
    from contextlib import closing

    result = {
        "database": "absent",
        "worker_locked": False,
        "emergency_stop": False,
        "heartbeat": "inactive",
        "counts": {},
    }
    try:
        root = state_dir(create=False)
        lock = root / "worker.lock"
        path = root / "reviews.sqlite"
        if root.is_symlink() or lock.is_symlink() or path.is_symlink():
            raise ValueError("Linked queue files")
        if lock.exists():
            with lock.open("rb") as stream:
                try:
                    fcntl.flock(stream, fcntl.LOCK_SH | fcntl.LOCK_NB)
                except BlockingIOError:
                    result["worker_locked"] = True
                    result["heartbeat"] = "unknown"
        if path.exists():
            with closing(
                sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=1)
            ) as db:
                db.execute("BEGIN")
                result["emergency_stop"] = stopped(db)
                known = {
                    "queued",
                    "running",
                    "complete",
                    "paused",
                    "pausing",
                    "cancelling",
                    "failed",
                    "interrupted",
                    "cancelled",
                }
                for state, count in db.execute(
                    "SELECT state, COUNT(*) FROM jobs GROUP BY state"
                ):
                    label = state if state in known else "unknown"
                    result["counts"][label] = result["counts"].get(label, 0) + count
                if db.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='balance_tasks'"
                ).fetchone():
                    result["balance_pending"] = db.execute(
                        "SELECT count(*) FROM balance_tasks WHERE state='pending'"
                    ).fetchone()[0]
                beat = db.execute(
                    "SELECT value FROM settings WHERE key='worker_heartbeat'"
                ).fetchone()
                if result["worker_locked"] and beat:
                    age = time.time() - int(beat[0])
                    result["heartbeat"] = "recent" if 0 <= age <= 20 else "stale"
                result["database"] = "readable"
    except (sqlite3.Error, OSError, ValueError, RuntimeError, TypeError, OverflowError):
        return {
            "database": "unavailable",
            "worker_locked": None,
            "heartbeat": "unknown",
            "emergency_stop": None,
            "counts": {},
        }
    return result


def _heartbeat(db):
    now = int(time.time())
    db.execute(
        """INSERT INTO settings(key,value) VALUES('worker_heartbeat',?)
        ON CONFLICT(key) DO UPDATE SET value=excluded.value
        WHERE ABS(excluded.value-settings.value)>=5""",
        (now,),
    )


def worker_locked():
    with (state_dir() / "worker.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        return False


def review_status(job: str = "") -> dict:
    """List the latest 25 jobs or retrieve one job's local history and output location."""
    with database() as db:
        if not job:
            return {
                "emergency_stop": stopped(db),
                "worker_locked": worker_locked(),
                "jobs": [
                    dict(r)
                    for r in db.execute(
                        "SELECT id,state,stage,attempts,CASE WHEN sha LIKE 'pass:%' THEN 'production' ELSE 'review' END AS kind FROM jobs ORDER BY rowid DESC LIMIT 25"
                    )
                ],
            }
        row = get(db, job)
        result = {
            k: row[k] for k in ("id", "state", "stage", "target", "attempts", "detail")
        }
        result.update(balance_queue.status(db, job))
        result["recorded_manifest_sha256"] = _recorded_hash(db, row)
        result["kind"] = "production" if row["sha"].startswith("pass:") else "review"
        result["history"] = [
            dict(r)
            for r in db.execute(
                "SELECT at,state,stage,detail FROM history WHERE job=? ORDER BY rowid",
                (job,),
            )
        ]
        if row["attempts"]:
            result["folder"] = str(folder(row))
        return result


def control_review(job: str, action: str) -> dict:
    """Pause or resume at stage boundaries, or cancel an active or queued audio review."""
    with database() as db:
        row = get(db, job)
        state = row["state"]
        if state == "complete":
            response = balance_queue.control(db, job, action, stopped(db))
            if response:
                return response
        if action == "pause" and state in ("queued", "running"):
            new = "paused" if state == "queued" else "pausing"
        elif action == "resume" and state in ("paused", "pausing") and not stopped(db):
            new = "queued" if row["stage"] == "pending" else "running"
        elif action == "cancel" and state in ("queued", "paused", "running", "pausing"):
            new = "cancelled" if row["stage"] == "pending" else "cancelling"
        else:
            raise ValueError("Invalid transition or local stop is active")
        mark(db, job, new, row["stage"])
        return {"job": job, "state": new}


def stop_reviews() -> dict:
    """Stop this queue and multi-stage GarageBand passes at their next boundary. Reset locally only."""
    with database() as db:
        db.execute("INSERT OR REPLACE INTO settings VALUES('stop',1)")
        db.execute("""INSERT INTO settings(key,value) VALUES('project_stop_epoch',1)
                      ON CONFLICT(key) DO UPDATE SET value=value+1""")
        db.execute(
            "UPDATE balance_tasks SET state='paused' WHERE state='pending' AND parent IN (SELECT id FROM jobs WHERE state='complete')"
        )
        for row in db.execute(
            "SELECT * FROM jobs WHERE state IN ('queued','running','pausing','paused')"
        ).fetchall():
            new = "paused" if row["stage"] == "pending" else "cancelling"
            mark(db, row["id"], new, row["stage"])
    return {"emergency_stop": True}


def check_source(row):
    spec = production_spec(row)
    if spec:
        if origin := spec.get("preferences", {}).get("transition_revision"):
            from listening import _vote_hash

            with database() as db:
                ballot = db.execute(
                    "SELECT * FROM listening WHERE id=?", (origin["trial"],)
                ).fetchone()
                pin = db.execute(
                    "SELECT sha FROM preference_receipts WHERE trial=?",
                    (origin["trial"],),
                ).fetchone()
            if (
                not ballot
                or not pin
                or pin[0] != origin["decision_sha256"]
                or _vote_hash(ballot) != pin[0]
            ):
                raise ValueError("Transition decision changed since submission")
        if "project_identity" in spec:
            work = Path(row["source"]).parent / "Edit.band"
            if (
                work.resolve() != work
                or session_identity(work) != spec["project_identity"]
            ):
                raise ValueError("Saved project changed since export")
        if bundle := spec.get("stem_bundle"):
            path = media(Path(row["source"]).parent / "MixSession.json")
            if digest(path) != bundle["session_sha256"]:
                raise ValueError("Stem session changed since submission")
        for role, source in spec["paths"].items():
            src = media(source)
            if str(src) != source or digest(src) != spec["hashes"][role]:
                raise ValueError("Production input changed")
        return
    src = media(row["source"])
    if str(src) != row["source"] or digest(src) != row["sha"]:
        raise ValueError("Input changed")


def _verify_comparison(parent, production, status, baseline_hash=None):
    check = production.get("whole_mix")
    root = parent / "OriginalComparison"
    if (
        not check
        or root.is_symlink()
        or check["candidate_sha256"] != production["selected_sha256"]
    ):
        raise ValueError("Missing or mismatched whole mix")
    baseline_name = "Baseline" if baseline_hash else "Dry"
    if baseline_hash and check["source_sha256"] != baseline_hash:
        raise ValueError("Mixer baseline mismatch")
    previews = check["previews"]
    if not abs(previews["A"]["lufs"] - previews["B"]["lufs"]) <= 0.2:
        raise ValueError("Whole mix preview levels differ")
    for name, sha in (
        (baseline_name, check["source_sha256"]),
        ("A", previews["A"]["sha256"]),
        ("B", previews["B"]["sha256"]),
    ):
        path = root / (name + ".wav")
        if path.is_symlink() or not path.is_file() or digest(path) != sha:
            raise ValueError("Whole mix audio changed")
    decision = (
        "fail"
        if check["failures"]
        else "review"
        if check["review"] or check["event_count"]
        else "pass"
    )
    keep_selection = decision == "pass" and (not baseline_hash or status == "pass")
    retained = (
        production["selected"]
        if keep_selection
        else str(root / (baseline_name + ".wav"))
    )
    overall = max((decision, status), key=("pass", "review", "fail").index)
    if (
        check["technical_status"],
        production["technical_status"],
        production["retained"],
    ) != (decision, overall, retained):
        raise ValueError("Whole mix decision changed")
    return overall


def _save_hash(row, sha):
    """Pin a worker attempt before linking its final file. Never replace a pin on the same attempt."""
    with database() as db:
        current = get(db, row["id"])
        if (
            stopped(db)
            or current["state"] not in ("running", "pausing")
            or any(
                current[key] != row[key]
                for key in ("attempts", "sha", "source", "target")
            )
        ):
            raise ValueError("Job changed before final manifest")
        written = db.execute(
            """INSERT INTO output_hashes VALUES(?,?,?)
            ON CONFLICT(job) DO UPDATE SET attempt=excluded.attempt,sha=excluded.sha
            WHERE output_hashes.attempt<excluded.attempt""",
            (row["id"], row["attempts"], sha),
        )
        if written.rowcount != 1:
            raise ValueError("Manifest already recorded for this attempt")


def _recorded_hash(db, row, *, require=False):
    saved = db.execute(
        "SELECT attempt,sha FROM output_hashes WHERE job=?", (row["id"],)
    ).fetchone()
    if saved is None:
        return None  # Existing jobs completed before this schema.
    if saved["attempt"] == row["attempts"] and saved["sha"]:
        return saved["sha"]
    if require:
        raise ValueError("Missing recorded manifest for this attempt")
    return None


def verify_output(row, details=None, *, verified_review=None):
    check_source(row)
    root = review_dir(row)
    if root.resolve() != root or not root.is_dir():
        raise ValueError("Missing output")
    path = root / "Review.json"
    if (
        path.is_symlink()
        or not path.is_file()
        or path.stat().st_nlink != 1
        or path.stat().st_size > 2_000_000
    ):
        raise ValueError("Missing or linked review manifest")
    record_path = path
    raw = path.read_bytes()
    report = json.loads(raw)
    from review import verify_trials

    verify_trials(root, report)
    spec = production_spec(row)
    if spec:
        from review import verify_mastering_policy

        verify_mastering_policy(report, spec["preferences"].get("mastering_policy"))
    expected_input = row["sha"]
    if spec:
        parent = folder(row)
        manifest = parent / "Production.json"
        if (
            manifest.is_symlink()
            or not manifest.is_file()
            or manifest.stat().st_nlink != 1
            or manifest.stat().st_size > 2000000
        ):
            raise ValueError("Incomplete production")
        record_path = manifest
        raw = manifest.read_bytes()
        production = json.loads(raw)
        if production.get("room") != spec.get("room_origin", {}).get("decision"):
            raise ValueError("Room decision changed")
        if production.get("stem_bundle") != spec.get("stem_bundle"):
            raise ValueError("Stem session instructions changed")
        if production.get("harmony_requested") != spec.get("harmony"):
            raise ValueError("Harmony instructions changed")
        if spec.get("harmony") and details is not None:
            details["harmony_preview"] = production["harmony_preview"]
        transition = spec["preferences"].get("transition_revision")
        if transition:
            if (
                "revision_check" not in production
                or spec["hashes"]["source"] != transition["alternative_sha256"]
            ):
                raise ValueError("Missing transition revision or wrong source")
            if details is not None:
                details["transition_revision"] = transition
        stem_revision = spec["preferences"].get("stem_revision")
        if stem_revision and (not spec.get("stem_bundle") or spec.get("whole_mix")):
            raise ValueError("Invalid stem revision job")
        if bool(stem_revision) != ("revision_check" in production) and spec.get(
            "stem_bundle"
        ):
            raise ValueError("Missing or unexpected stem comparison")
        revision = spec["preferences"].get("vocal_revision")
        if production.get("preferences", {}).get("vocal_revision") != revision:
            raise ValueError("Vocal revision history changed")
        if revision and details is not None:
            details["vocal_revision"] = revision
        if spec.get("report_version", 0) >= 3 or "input_backups" in production:
            if production.get("input_backups") != spec["hashes"]:
                raise ValueError("Input backup registration mismatch")
            verify_inputs(parent / "Inputs", spec["hashes"])
            if details is not None:
                details["input_backups"] = spec["hashes"]
        if spec.get("report_version") or "report_sha256" in production:
            page = parent / "Report.html"
            if (
                page.is_symlink()
                or not page.is_file()
                or digest(page) != production.get("report_sha256")
                or digest(path) != production.get("review_sha256")
            ):
                raise ValueError("Production report changed")
            if details is not None:
                details["report"] = str(page)
                details["history"] = production["history"]
                details["recovered_from_master"] = production.get(
                    "recovered_from_master", False
                )
                details["retained"] = production["retained"]
            if (
                not stem_revision
                and not transition
                and not spec.get("whole_mix")
                and "vocal" not in spec["hashes"]
                and (
                    production["retained"] != production["selected"]
                    or production["technical_status"] != report["technical_status"]
                )
            ):
                raise ValueError("Invalid master retention")
        hashes = spec["hashes"]
        names = {"Mono.wav", "Quiet.wav", "SmallSpeaker.wav"}
        if "vocal" in hashes:
            names.add("VocalMix.wav")
            if "stem_files" in production:
                if production["stem_files"] != ["Backing.wav", "Lead.wav"]:
                    raise ValueError("Invalid stem manifest")
                names.update(production["stem_files"])
        if (
            production["input_sha256"] != [hashes[k] for k in ROLES if k in hashes]
            or production.get("project_identity")
            != (spec["project_identity"] if spec.get("archive_project") else None)
            or production.get("mixer") != spec.get("mixer")
            or production.get("arrangement") != spec.get("arrangement")
            or production["preferences"] != spec["preferences"]
            or production["target_lufs"] != row["target"]
            or production["selected_sha256"] != report["selected_sha256"]
            or production["selected"] != str(root / report["selected_file"])
            or set(production["checks"]) != names
            or production["release_approved"] is not False
        ):
            raise ValueError("Mismatched production")
        for name in names:
            asset = parent / name
            if (
                asset.is_symlink()
                or not asset.is_file()
                or digest(asset) != production["checks"][name]
            ):
                raise ValueError("Playback or mix changed")
        if "vocal" in hashes:
            if spec.get("report_version", 0) >= 16 and not production.get(
                "stem_session_sha256"
            ):
                raise ValueError("Missing stem session")
            if spec.get("report_version", 0) >= 6:
                performance = production["diagnosis"].get("vocal_review", {})
                expected_basis = "guide" if "guide" in hashes else "equal temperament"
                if performance.get("basis") != expected_basis or (
                    "entries" in performance
                ) != ("guide" in hashes):
                    raise ValueError("Vocal review basis does not match queued inputs")
            policy = spec["preferences"].get("vocal_policy", {})
            vocal = production.get("vocal", {})
            if policy.get("render_check") and not production.get("vocal_replay"):
                raise ValueError("Missing vocal replay evidence")
            pitch_requested = (
                spec.get("report_version", 0) >= 7
                and "guide" in hashes
                and policy.get("mode") == "adaptive"
            )
            if pitch_requested != ("pitch_preview" in production):
                raise ValueError("Pitch alternative decision missing or unexpected")
            if pitch_requested:
                from pitch_preview import verify_pitch

                verify_pitch(parent, hashes, production["pitch_preview"])
                if details is not None:
                    details["pitch_preview"] = production["pitch_preview"]
            timing_requested = pitch_requested and spec.get("report_version", 0) >= 8
            if timing_requested != ("timing_preview" in production):
                raise ValueError("Timing alternative decision missing or unexpected")
            if timing_requested:
                from timing_preview import verify_timing

                verify_timing(parent, hashes, production["timing_preview"])
                if details is not None:
                    details["timing_preview"] = production["timing_preview"]
            if timing_requested and spec["report_version"] >= 9:
                from vocal_context import KINDS, verify_context

                for kind in KINDS:
                    if production[kind + "_preview"]["status"] == "preview":
                        verify_context(parent, kind, production)
            if "processor" in policy:
                expected = "dry" if policy["mode"] == "dry" else policy["processor"]
                if vocal.get("processor") != expected:
                    raise ValueError("Vocal treatment differs from queued policy")
                if expected == "selective":
                    from vocal_space import verify_controls

                    verify_controls(vocal)
            if details is not None:
                details["vocal"] = vocal
        if spec.get("report_version", 0) >= 5 or "outcomes" in production:
            from outcome import HOLD

            outcomes = production.get("outcomes")
            if not outcomes or len(outcomes["windows"]) != len(
                production["diagnosis"]["findings"]
            ):
                raise ValueError("Missing measurement outcomes")
            if len(outcomes["alerts"]) != min(60, outcomes["alert_count"]) or bool(
                outcomes["alert_count"]
            ) != (HOLD in production.get("whole_mix", {}).get("review", [])):
                raise ValueError("Inconsistent stem safety decision")
            if details is not None:
                details["outcomes"] = outcomes
        if spec.get("report_version", 0) >= 13:
            from structure import verify_map as verify_transitions

            verify_transitions(
                parent / "Inputs" / "source.wav",
                "backing" if "vocal" in hashes else "mix",
                production["diagnosis"].get("transition_map"),
                repeats=spec["report_version"] >= 17,
                sample_offsets=spec["report_version"] >= 18,
            )
        if spec.get("report_version", 0) >= 15:
            from polarity import flagged, verify_polarity

            alternatives = production.get("polarity_previews", {})
            verify_polarity(
                parent, hashes, flagged(production["diagnosis"]), alternatives
            )
            if details is not None:
                details["polarity_previews"] = alternatives
        if spec.get("report_version", 0) >= 14:
            from transition_preview import verify_transition

            preview = production.get("transition_preview")
            verify_transition(
                parent,
                hashes["source"],
                production["diagnosis"]["transition_map"],
                preview,
            )
            if details is not None:
                details["transition_preview"] = preview
        if spec.get("report_version", 0) >= 12:
            from harmonic_map import verify_map

            verify_map(
                parent / "Inputs" / "source.wav",
                "backing" if "vocal" in hashes else "mix",
                production["diagnosis"].get("harmonic_map"),
            )
        if spec.get("report_version", 0) >= 11:
            from hum_preview import candidates, verify_hum

            requested = candidates(production["diagnosis"])
            decisions = production.get("hum_previews", {})
            verify_hum(parent, hashes, requested, decisions)
            if details is not None:
                details["hum_previews"] = decisions
        if details is not None and "diagnosis" in production:
            details["diagnosis"] = production["diagnosis"]
        expected_input = production["checks"].get("VocalMix.wav", hashes["source"])
    if (
        report["input_sha256"] != expected_input
        or report["target_lufs"] != row["target"]
        or report["technical_status"] not in ("pass", "review", "fail")
    ):
        raise ValueError("Mismatched manifest")
    for name, sha in (
        ("Premaster", report["source_sha256"]),
        ("Candidate", report["candidate_sha256"]),
        ("A", report["previews"]["A"]["sha256"]),
        ("B", report["previews"]["B"]["sha256"]),
    ):
        p = root / (name + ".wav")
        if p.is_symlink() or not p.is_file() or digest(p) != sha:
            raise ValueError("Output changed")
    if "selected_file" in report:
        expected = (
            "Candidate.wav" if report["trials"][-1]["promote"] else "Premaster.wav"
        )
        if (
            report["selected_file"] != expected
            or report["selected_sha256"]
            != report[
                "candidate_sha256" if expected == "Candidate.wav" else "source_sha256"
            ]
            or (expected == "Candidate.wav" and report["technical_status"] != "pass")
        ):
            raise ValueError("Invalid selection")
    status = report["technical_status"]
    if spec and (stem_revision or (transition and not spec.get("whole_mix"))):
        from revision_guard import verify_guard

        guard = production["revision_check"]
        if (
            guard["local_status"] != status
            or guard["local_mix"] != production["selected"]
        ):
            raise ValueError("Revision master changed")
        verify_guard(parent, production)
        status = guard["status"]
        if details is not None:
            details["revision_check"] = guard
            if stem_revision:
                details["stem_revision"] = stem_revision
    if spec and (spec.get("whole_mix") or "whole_mix" in production):
        guarded = spec.get("report_version", 0) >= 10 and bool(revision or transition)
        if guarded != ("revision_check" in production):
            raise ValueError("Missing or unexpected revision check")
        local = production
        if guarded:
            guard = production["revision_check"]
            local = {
                **production,
                "technical_status": guard["local_status"],
                "retained": guard["local_mix"],
            }
        status = _verify_comparison(
            parent,
            local,
            report["technical_status"],
            spec["hashes"].get("baseline"),
        )
        if guarded:
            from revision_guard import verify_guard

            verify_guard(parent, production)
            status = guard["status"]
            if details is not None:
                details["revision_check"] = guard
        if details is not None and "arrangement" in spec:
            details["arrangement"] = spec["arrangement"]
            details["baseline"] = spec["paths"]["baseline"]
        if details is not None and "mixer" in spec:
            details["mixer"] = spec["mixer"]
            details["baseline"] = spec["paths"]["baseline"]
        if details is not None:
            details.update(
                whole_mix=production["whole_mix"],
                retained=production["retained"],
                vocal_policy=spec["preferences"].get("vocal_policy"),
                deess=production.get("deess"),
                vocal_replay=production.get("vocal_replay"),
            )
    if spec and (spec.get("report_version", 0) >= 2 or "playback" in production):
        from playback import verify_checks

        verify_checks(parent, production["playback"], media(production["retained"]))
        if details is not None:
            details["playback"] = production["playback"]
    if (
        spec
        and "reference" in spec["hashes"]
        and (spec.get("report_version", 0) >= 4 or "reference_comparison" in production)
    ):
        from reference_pair import verify_reference

        if not isinstance(production.get("reference_comparison"), dict):
            raise ValueError("Missing reference comparison")
        verify_reference(
            parent,
            media(production["retained"]),
            parent / "Inputs" / "reference.wav",
            spec["hashes"]["reference"],
            production["reference_comparison"],
        )
        if details is not None:
            details["reference_comparison"] = production["reference_comparison"]
            details["reference_delta_db"] = production["reference_delta_db"]
    if spec and (spec.get("delivery_inventory") or "delivery" in production):
        from delivery_inventory import inventory, receipt

        if production.get("delivery") != inventory(parent, production):
            raise ValueError("Delivery inventory changed")
        if details is not None:
            details["delivery"] = receipt(parent, production)
    with database() as db:
        saved = _recorded_hash(db, row, require=True)
    calculated = hashlib.sha256(raw).hexdigest()
    if (
        (saved and saved != calculated)
        or record_path.is_symlink()
        or record_path.stat().st_nlink != 1
        or digest(record_path) != calculated
    ):
        raise ValueError("Final manifest differs from the worker record")
    if details is not None:
        details["recorded_manifest_sha256"] = saved
    if verified_review is not None:
        verified_review.update(report)
    return status


def review_result(job: str) -> dict:
    """Verify completed local files again and read the technical decision. No audio leaves the machine."""
    with database() as db:
        row = get(db, job)
    if row["state"] != "complete":
        raise ValueError("Review is not complete")
    path = review_dir(row) / "Review.json"
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 2_000_000:
        raise ValueError("Missing report")
    data = path.read_bytes()
    details = {}
    status = verify_output(row, details)
    if path.read_bytes() != data:
        raise ValueError("Report changed")
    report = json.loads(data)
    with database() as db:
        details.update(balance_queue.status(db, job))
    return {
        **{
            k: report[k]
            for k in (
                "technical_status",
                "failures",
                "review",
                "trials",
                "stop_reason",
                "earlier_previews",
                "selected_file",
                "personal_hold",
                "mastering_preferences",
                "selected_sha256",
                "target_lufs",
            )
            if k in report
        },
        "release_approved": False,
        "listening_required": True,
        "technical_status": status,
        **details,
    }


def monitor_parent(pid):
    # An interrupted worker must not leave a paused renderer holding the queue lock.
    while os.getppid() == pid:
        time.sleep(0.5)
    os.killpg(os.getpid(), signal.SIGTERM)


def _saved_assets(spec, report, result):
    names = [
        "Review/" + name
        for name in ("Review.json", "Premaster.wav", "Candidate.wav", "A.wav", "B.wav")
    ]
    if origin := checkpoint_origin(spec["preferences"]):
        names.append("Revision/Parent.wav")
        if origin.get("parent_history_sha256"):
            names.append("Revision/ParentHistory.jsonl")
        if origin.get("chain_source"):
            names.append("Revision/Baseline.wav")
        if origin.get("parent_premaster_sha256"):
            names.append("Revision/ParentPremaster.wav")
        if prior := origin.get("parent_bundle"):
            from stem_session import bundle_files

            names.extend(
                "Revision/" + name for name in bundle_files(prior, prior["mix_sha256"])
            )
    if report.get("room") != spec.get("room_origin", {}).get("decision"):
        raise ValueError("Room checkpoint changed")
    if report.get("room"):
        from room_delivery import assets

        names.extend(assets(report["room"]))
    if report.get("stem_bundle") != spec.get("stem_bundle"):
        raise ValueError("Stem checkpoint changed")
    if bundle := spec.get("stem_bundle"):
        from stem_session import bundle_files

        names.extend(bundle_files(bundle, spec["hashes"]["source"]))
    if result.get("earlier_previews"):
        names.extend(
            ["Review/Earlier.wav", "Review/EarlierA.wav", "Review/EarlierB.wav"]
        )
    if "vocal" in spec["paths"]:
        names.extend(["VocalMix.wav", "Backing.wav", "Lead.wav"])
    if spec.get("report_version", 0) >= 3 or "input_backups" in report:
        if report.get("input_backups") != spec["hashes"]:
            raise ValueError("Input backup registration mismatch")
        names.extend("Inputs/" + key + ".wav" for key in spec["hashes"])
    return names


def _asset_hash(root, name):
    path = root / name
    if path.resolve() != path or not path.is_file():
        raise ValueError("Invalid checkpoint file")
    return digest(path)


def save_delivery_checkpoint(row, spec, report, result):
    root = folder(row)
    if "input_backups" in report:
        verify_inputs(root / "Inputs", spec["hashes"])
    hashes = {
        name: _asset_hash(root, name) for name in _saved_assets(spec, report, result)
    }
    review = json.loads((root / "Review" / "Review.json").read_text())
    from review import verify_trials

    verify_trials(root / "Review", review)
    from review import verify_mastering_policy

    verify_mastering_policy(review, spec["preferences"].get("mastering_policy"))
    if review.get("earlier_previews") != result.get("earlier_previews"):
        raise ValueError("Earlier trial differs from checkpoint")
    if (
        hashes["Review/Premaster.wav"] != review["source_sha256"]
        or hashes["Review/Candidate.wav"] != review["candidate_sha256"]
        or any(
            hashes[f"Review/{label}.wav"] != review["previews"][label]["sha256"]
            for label in ("A", "B")
        )
        or review["input_sha256"]
        != hashes.get("VocalMix.wav", spec["hashes"]["source"])
        or review["selected_file"] != result["selected_file"]
    ):
        raise ValueError("Cannot checkpoint unverified master")
    payload = json.dumps(
        {"spec": row["sha"], "report": report, "result": result, "assets": hashes},
        allow_nan=False,
    )
    with database() as db:
        current = get(db, row["id"])
        if stopped(db) or current["state"] not in ("running", "pausing"):
            raise RuntimeError("Stopped")
        db.execute("INSERT INTO delivery_checkpoints VALUES(?,?)", (row["id"], payload))
        mark(db, row["id"], current["state"], "master_checkpoint")


def validated_checkpoint(row, spec):
    check_source(row)
    root = folder({**row, "attempts": 1})
    target = folder({**row, "attempts": 2})
    if target.exists() or target.is_symlink():
        raise ValueError("Recovery destination occupied")
    if (root / "Production.json").exists() or (root / "Production.json").is_symlink():
        raise ValueError("Existing final manifest requires inspection")
    with database() as db:
        saved = db.execute(
            "SELECT payload FROM delivery_checkpoints WHERE job=?", (row["id"],)
        ).fetchone()
    if not saved:
        raise ValueError("No master checkpoint")
    data = json.loads(saved[0])
    if data["result"]["selected_file"] not in ("Candidate.wav", "Premaster.wav"):
        raise ValueError("Unexpected checkpoint selection")
    if data["report"]["preferences"] != spec["preferences"]:
        raise ValueError("Checkpoint preferences changed")
    if data["report"].get("harmony_requested") != spec.get("harmony"):
        raise ValueError("Harmony checkpoint changed")
    if data["spec"] != row["sha"] or any(
        _asset_hash(root, name) != data["assets"][name]
        for name in _saved_assets(spec, data["report"], data["result"])
    ):
        raise ValueError("Master checkpoint changed")
    return root, data


def resume_delivery(row, spec, checkpoint):
    from production import finish_delivery

    root, data = validated_checkpoint(row, spec)
    destination = folder(row)
    destination.mkdir(mode=0o700)
    (destination / "Review").mkdir(mode=0o700)
    if origin := checkpoint_origin(spec["preferences"]):
        (destination / "Revision").mkdir(mode=0o700)
        if origin.get("parent_bundle"):
            (destination / "Revision" / "Editable").mkdir(mode=0o700)
    if spec.get("stem_bundle"):
        (destination / "Editable").mkdir(mode=0o700)
    if spec.get("room_origin"):
        (destination / "Room").mkdir(mode=0o700)
    if "input_backups" in data["report"]:
        (destination / "Inputs").mkdir(mode=0o700)
    for name in _saved_assets(spec, data["report"], data["result"]):
        with (
            (root / name).open("rb") as source,
            (destination / name).open("xb") as target,
        ):
            shutil.copyfileobj(source, target)
        if _asset_hash(destination, name) != data["assets"][name]:
            raise ValueError("Changed while copying checkpoint")
    data["result"]["folder"] = str(destination / "Review")
    paths = [media(spec["paths"][key]) for key in ROLES if key in spec["paths"]]
    data["report"]["recovered_from_master"] = True
    finish_delivery(
        destination,
        paths,
        data["report"],
        data["result"],
        checkpoint,
        spec.get("mixer"),
        arrangement=spec.get("arrangement"),
        project_identity=spec["project_identity"]
        if spec.get("archive_project")
        else None,
        save_hash=lambda sha: _save_hash(row, sha),
    )


def child(job, parent):
    if os.getpgrp() != os.getpid() or parent is None or parent != os.getppid():
        raise RuntimeError("Use --once or --watch to run the queue")
    threading.Thread(target=monitor_parent, args=(parent,), daemon=True).start()
    from review import _audition

    def checkpoint(stage):
        while True:
            with database() as db:
                row = get(db, job)
                if stopped(db) or row["state"] not in ("running", "paused", "pausing"):
                    raise RuntimeError("Stopped")
                if row["state"] == "running":
                    mark(db, job, "running", stage)
                    break
                if row["state"] == "pausing":
                    mark(db, job, "paused", stage)
            time.sleep(0.25)
        check_source(row)

    with database() as db:
        row = get(db, job)
    if row["attempts"] == 2:
        with database() as db:
            restart = db.execute(
                "SELECT * FROM early_retries WHERE job=?", (job,)
            ).fetchone()
        if restart:
            if any(
                row[k] != restart[k] for k in ("sha", "source", "target")
            ) or not _unused_output(row):
                raise ValueError("Early recovery inputs or destination changed")
        elif not row["sha"].startswith("pass:"):
            raise ValueError("Missing early retry authorization")
    else:
        restart = None
    checkpoint("decode")
    spec = production_spec(row)
    if spec:
        from production import _produce

        if row["attempts"] == 2 and not restart:
            resume_delivery(row, spec, checkpoint)
            return
        paths = spec["paths"]
        _produce(
            paths["source"],
            paths.get("reference", ""),
            paths.get("vocal", ""),
            row["target"],
            None,
            destination=folder(row),
            checkpoint=checkpoint,
            preferences=spec["preferences"],
            guide=paths.get("guide", ""),
            harmony=spec.get("harmony"),
            stem_bundle=spec.get("stem_bundle"),
            room_origin=spec.get("room_origin"),
            include_pitch=spec.get("report_version", 0) >= 7,
            include_timing=spec.get("report_version", 0) >= 8,
            include_context=spec.get("report_version", 0) >= 9,
            include_hum=spec.get("report_version", 0) >= 11,
            include_transition=spec.get("report_version", 0) >= 14,
            include_repeats=spec.get("report_version", 0) >= 17,
            sample_offsets=spec.get("report_version", 0) >= 18,
            include_polarity=spec.get("report_version", 0) >= 15,
            baseline=paths.get("baseline"),
            mixer=spec.get("mixer"),
            arrangement=spec.get("arrangement"),
            project_identity=spec["project_identity"]
            if spec.get("archive_project")
            else None,
            save_hash=lambda sha: _save_hash(row, sha),
            save_review=lambda report, result: save_delivery_checkpoint(
                row, spec, report, result
            ),
        )
    else:
        _audition(
            row["source"],
            row["target"],
            folder(row),
            checkpoint,
            lambda sha: _save_hash(row, sha),
        )


def finish(job, recovery=False):
    with database() as db:
        row = get(db, job)
    try:
        detail = verify_output(row)
        state = "complete"
    except VERIFY_ERRORS:
        state = "interrupted" if recovery else "failed"
        detail = "No verified manifest. Inspect local files before a new job."
    with database() as db:
        current = get(db, job)
        if current["state"] == "cancelling" or stopped(db):
            state, detail = "cancelled", "Check for partial output"
        mark(db, job, state, current["stage"], detail)
        if state == "complete":
            db.execute("DELETE FROM delivery_checkpoints WHERE job=?", (job,))


def recover():
    with database() as db:
        rows = db.execute("""SELECT * FROM jobs WHERE stage!='pending'
            AND state IN ('running','paused','pausing','cancelling')""").fetchall()
    for row in rows:
        if not retry_unstarted(row) and not retry_delivery(row):
            finish(row["id"], True)


def _unused_output(row):
    for attempt in (1, 2):
        path = folder({**row, "attempts": attempt})
        try:
            path.lstat()
        except FileNotFoundError:
            continue
        return False
    return True


def retry_unstarted(row):
    """Only reconcile a dead worker before any output directory was created."""
    if (
        row["attempts"] != 1
        or row["stage"] not in ("preflight", "decode", "analysis")
        or row["state"] not in ("running", "pausing", "paused")
    ):
        return False
    try:
        check_source(row)
        if not _unused_output(row):
            return False
    except VERIFY_ERRORS:
        return False
    with database() as db:
        current = get(db, row["id"])
        if (
            stopped(db)
            or current["state"] not in ("running", "pausing", "paused")
            or any(
                current[k] != row[k]
                for k in ("attempts", "stage", "sha", "source", "target")
            )
            or db.execute(
                "SELECT 1 FROM delivery_checkpoints WHERE job=?", (row["id"],)
            ).fetchone()
            or db.execute(
                "SELECT 1 FROM early_retries WHERE job=?", (row["id"],)
            ).fetchone()
        ):
            return False
        db.execute(
            "INSERT INTO early_retries VALUES (?,?,?,?)",
            (row["id"], row["sha"], row["source"], row["target"]),
        )
        state = "queued" if current["state"] == "running" else "paused"
        mark(
            db,
            row["id"],
            state,
            "pending",
            "Interrupted before output creation. One verified restart available",
        )
        return True


def retry_delivery(row):
    if (
        row["attempts"] == 1
        and row["sha"].startswith("pass:")
        and row["state"] != "cancelling"
    ):
        try:
            validated_checkpoint(row, production_spec(row))
        except VERIFY_ERRORS:
            pass
        else:
            with database() as db:
                current = get(db, row["id"])
                if not stopped(db) and current["state"] in (
                    "running",
                    "paused",
                    "pausing",
                ):
                    state = "queued" if current["state"] == "running" else "paused"
                    mark(
                        db,
                        row["id"],
                        state,
                        "pending",
                        "Verified master available for one delivery retry",
                    )
                    return True
    return False


def terminate(proc):
    if proc.poll() is None:
        try:
            os.killpg(proc.pid, signal.SIGTERM)
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGKILL)
            proc.wait()
        except ProcessLookupError:
            pass


def run_one(lock):
    if balance_queue.advance():
        return True
    with database() as db:
        _heartbeat(db)
        row = db.execute(
            "SELECT * FROM jobs WHERE state='queued' ORDER BY rowid LIMIT 1"
        ).fetchone()
        if stopped(db) or not row:
            return False
        job = row["id"]
        mark(db, job, "running", "preflight")
        db.execute("UPDATE jobs SET attempts=attempts+1 WHERE id=?", (job,))
    try:
        for attempt in range(3):
            try:
                check_source(row)
                break
            except OSError:
                if attempt == 2:
                    raise
                time.sleep(0.25 * (attempt + 1))
        if not all(shutil.which(t) for t in ("ffmpeg", "ffprobe")):
            raise RuntimeError("Missing FFmpeg or FFprobe")
        proc = subprocess.Popen(
            [
                sys.executable,
                str(Path(__file__).resolve()),
                "--child",
                job,
                "--parent",
                str(os.getpid()),
            ],
            start_new_session=True,
            pass_fds=(lock.fileno(),),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            while proc.poll() is None:
                with database() as db:
                    _heartbeat(db)
                    cancel = stopped(db) or get(db, job)["state"] == "cancelling"
                if cancel:
                    break
                time.sleep(0.25)
        finally:
            terminate(proc)
    except VERIFY_ERRORS as exc:
        with database() as db:
            current = get(db, job)
            status = "cancelled" if current["state"] == "cancelling" else "failed"
            mark(
                db,
                job,
                status,
                current["stage"],
                "Preflight or worker error: " + type(exc).__name__,
            )
        return True
    if proc.returncode:
        with database() as db:
            current = get(db, job)
        if (proc.returncode < 0 and retry_unstarted(current)) or retry_delivery(
            current
        ):
            return True
    finish(job)
    return True


def worker(watch=False):
    with (state_dir() / "worker.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        recover()
        while True:
            ran = run_one(lock)
            if not watch:
                return ran
            if not ran:
                with database() as db:
                    if stopped(db):
                        return
                time.sleep(2)


def background():
    with database() as db:
        if stopped(db) or worker_locked():
            raise SystemExit("Check --status for active worker or emergency stop")
    proc = subprocess.Popen(
        [sys.executable, str(Path(__file__).resolve()), "--watch"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    for _ in range(300):
        if proc.poll() is not None:
            raise SystemExit("Worker exited. Run --watch for details")
        if worker_locked():
            print("Worker lock acquired. Use --status to monitor and --stop to halt.")
            return
        time.sleep(0.1)
    raise SystemExit("Startup unconfirmed. Check --status before retrying")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group(required=True)
    for name in ("watch", "once", "stop", "reset-stop", "status", "background"):
        mode.add_argument("--" + name, action="store_true")
    mode.add_argument("--child", help=argparse.SUPPRESS)
    parser.add_argument("--parent", type=int, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.child:
        child(args.child, args.parent)
    elif args.background:
        background()
    elif args.stop:
        print(stop_reviews())
    elif args.reset_stop:
        with database() as db:
            db.execute("DELETE FROM settings WHERE key='stop'")
    elif args.status:
        print(json.dumps(review_status(), indent=2))
    else:
        worker(args.watch)
