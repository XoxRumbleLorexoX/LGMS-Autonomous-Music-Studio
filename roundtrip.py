"""Verified, explicitly requested mixer revisions on a new GarageBand working copy."""

import asyncio
import fcntl
import json
import os
import shutil
import time
from contextlib import asynccontextmanager, contextmanager
from pathlib import Path

from bounce import digest, inspect_audio, standard_pcm
from jobs import enqueue_mixer_revision, queue_health
from mix_check import parse_rows
from project_stop import project_run
from projects import fingerprint, require_saved, snapshot, verify_session


@asynccontextmanager
async def exclusive_session(gate):
    """One GarageBand writer per user even across separate Desktop plugin processes."""
    async with gate:
        with writer_lock():
            yield


@contextmanager
def writer_lock():
    folder = Path.home() / "Library/Application Support/LGMS"
    folder.mkdir(mode=0o700, exist_ok=True, parents=True)
    with open(
        folder / "garageband.lock",
        "a",
        opener=lambda path, flags: os.open(path, flags | os.O_NOFOLLOW, 0o600),
    ) as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise RuntimeError("Another LGMS session is using GarageBand") from exc
        yield


def validate(tracks):
    if not tracks:
        raise ValueError("Provide an explicit mixer change")
    seen = set()
    for edit in tracks:
        i = edit.get("track")
        if type(i) is not int or i < 1 or i in seen or not (set(edit) - {"track"}):
            raise ValueError("Use unique one-based track numbers with volume or pan")
        seen.add(i)
        for key, value in edit.items():
            if key == "track":
                continue
            if (
                key not in ("volume", "pan")
                or type(value) is not int
                or not 0 <= value <= (233 if key == "volume" else 127)
            ):
                raise ValueError("Use integer volume 0–233 or pan 0–127")


def decode(path, output):
    spec = inspect_audio(path)
    if spec["rate"] < 16000 or spec["frames"] * spec["channels"] > 32_000_000:
        raise ValueError("Export exceeds production input limits")
    standard_pcm(path, output, spec)
    return {k: spec[k] for k in ("rate", "frames", "channels")}


def _project_request(request_id, signature=None, working=None):
    """Resolve a local request or bind it once, before any edit or provider action."""
    from jobs import database
    from submissions import _token

    token = _token(request_id)
    with database() as db:
        db.execute("""CREATE TABLE IF NOT EXISTS project_requests(
            token TEXT PRIMARY KEY, signature TEXT NOT NULL, working TEXT NOT NULL)""")
        saved = db.execute(
            "SELECT signature,working FROM project_requests WHERE token=?", (token,)
        ).fetchone()
        if saved:
            if signature is not None and signature != saved["signature"]:
                raise ValueError("Project request ID already used with different instructions")
            if working is not None:
                raise ValueError("Project request already started. Check project_pass_status")
            return saved["working"]
        if working is not None:
            db.execute(
                "INSERT INTO project_requests VALUES(?,?,?)", (token, signature, str(working))
            )
    return None


async def run_project_pass(gate, kind, arguments, start):
    """An exact retry only inspects the original pass, even after provider failure."""
    import hashlib

    request_id = arguments["request_id"]
    if not request_id:
        async with project_run(), exclusive_session(gate):
            return await start(None)
    payload = json.dumps([kind, arguments], sort_keys=True, allow_nan=False)
    signature = hashlib.sha256(payload.encode()).hexdigest()

    def bind(work):
        _project_request(request_id, signature, work)

    async with exclusive_session(gate):
        prior = await asyncio.to_thread(_project_request, request_id, signature)
        if prior is None:
            async with project_run():
                return await start(bind)
    # Status performs its own writer-lock check. Never nest the two locks.
    return await asyncio.to_thread(project_pass_status, request_id=request_id)


async def mix_pass(project, tracks, target, config, front, dispatch, bind=None, frozen_preferences=None):
    validate(tracks)
    tracks = sorted(tracks, key=lambda edit: edit["track"])
    if not -30 <= target <= -10:
        raise ValueError("Invalid loudness target")
    for name, required in {
        "visualfart": {
            "gb_open_project",
            "gb_save_project",
            "gb_close_project",
            "gb_export_song",
        },
        "yuta": {"set_mix"},
    }.items():
        if not required.issubset(config.get(name, {}).get("allowed_tools", [])):
            raise ValueError("Missing local mixer or project permissions")
    if not all(shutil.which(t) for t in ("node", "ffmpeg", "ffprobe")):
        raise RuntimeError("Missing Node, FFmpeg or FFprobe")
    async def ready():
        if (await asyncio.to_thread(queue_health))["emergency_stop"] is not False:
            raise RuntimeError("Review queue stopped or unavailable")

    await ready()
    if await asyncio.to_thread(front) is not None:
        raise ValueError("Close open projects before starting")
    session = await asyncio.to_thread(snapshot, project)
    work = Path(session["working"])
    if bind is not None:
        await asyncio.to_thread(bind, work)
    root = work.parent
    journal = root / "Mixer.jsonl"

    def mark(stage, **details):
        with journal.open("a") as f:
            print(
                json.dumps({"at": time.time(), "stage": stage, **details}),
                file=f,
                flush=True,
            )
            os.fsync(f.fileno())

    async def call(tool, args=None, **kwargs):
        await ready()
        provider = "yuta" if tool == "set_mix" else "visualfart"
        result = await dispatch(provider, tool, args or {}, str(work), **kwargs)
        if result.get("isError"):
            raise RuntimeError("Unconfirmed " + tool)
        return result

    async def read():
        return parse_rows(await call("set_mix", {"tracks": []}))

    async def bounce(name):
        reply = await call("gb_export_song", {"format": "aiff"})
        path = Path(reply["confirmed_export"])
        if path.parent != root or path.is_symlink():
            raise ValueError("Unexpected export path")
        output = root / (name + ".wav")
        info = await asyncio.to_thread(decode, path, output)
        sha = await asyncio.to_thread(digest, output)
        mark(name, sha256=sha, **info)
        return output, info, sha

    try:
        mark("snapshot", sha256=session["sha256"])
        await call("gb_open_project")
        await asyncio.to_thread(require_saved, work)
        before = await read()
        expected = [dict(row) for row in before]
        for edit in tracks:
            if edit["track"] > len(before):
                raise ValueError("Missing track")
            expected[edit["track"] - 1].update(edit)
        if before == expected:
            raise ValueError("Requested settings already present")
        baseline, format_before, initial = await bounce("Baseline")
        await asyncio.to_thread(require_saved, work)
        previous = [{k: before[t["track"] - 1][k] for k in t} for t in tracks]
        mark("before_edit", before=previous, requested=tracks)
        response = await call("set_mix", {"tracks": tracks}, expected_rows=before)
        if not response.get("verified"):
            raise RuntimeError("Missing mixer verification")
        mark("readback", controls=response["controls"])
        await call("gb_save_project")
        await asyncio.to_thread(require_saved, work)
        await call("gb_close_project")
        saved = await asyncio.to_thread(verify_session, str(work))
        if not saved["changed"]:
            raise RuntimeError("No saved change")
        mark("saved_and_closed")
        await call("gb_open_project")
        await asyncio.to_thread(require_saved, work)
        if await read() != expected:
            raise RuntimeError("Mixer differs after reopen")
        mark("reopened_and_verified")
        edited, format_after, final = await bounce("Edited")
        if format_before != format_after or initial == final:
            raise RuntimeError("Exports differ in format or have identical PCM")
        if (
            await read() != expected
            or await asyncio.to_thread(digest, baseline) != initial
        ):
            raise RuntimeError("Mixer or baseline changed during export")
        await asyncio.to_thread(require_saved, work)
        if not (await asyncio.to_thread(verify_session, str(work)))["changed"]:
            raise RuntimeError("Working copy reverted")
        project_hash = await asyncio.to_thread(fingerprint, work)
        mark("queue_requested", working_sha256=project_hash)
        queued = await asyncio.to_thread(
            enqueue_mixer_revision,
            edited,
            baseline,
            final,
            initial,
            target,
            previous,
            response["controls"],
            project_hash,
            session["sha256"],
            frozen_preferences,
        )
        mark("queued", job=queued["job"])
        return {
            **session,
            **queued,
            "baseline": str(baseline),
            "edited": str(edited),
            "journal": str(journal),
            "before": previous,
            "controls": response["controls"],
            "reopened_verified": True,
            "queue": await asyncio.to_thread(queue_health),
            "release_approved": False,
        }
    except Exception as exc:
        mark("inspect_before_retry", failure=type(exc).__name__)
        raise RuntimeError(
            f"{exc}. Inspect {root} before retrying. No automatic replay."
        ) from exc


def _pass_journal(root):
    journals = [
        (name, root / filename)
        for name, filename in (
            ("mixer", "Mixer.jsonl"),
            ("arrangement", "ArrangementPass.jsonl"),
        )
        if (root / filename).exists() or (root / filename).is_symlink()
    ]
    if len(journals) != 1:
        raise ValueError("Expected exactly one mixer or arrangement journal")
    kind, path = journals[0]
    if (
        path.is_symlink()
        or not path.is_file()
        or path.stat().st_nlink != 1
        or path.stat().st_size > 2_000_000
    ):
        raise ValueError("Unsafe project journal")
    raw = path.read_bytes()
    last = None
    job = None
    for line in raw.splitlines(keepends=True):
        if not line.endswith(b"\n"):
            return kind, last, job, True
        item = json.loads(line)
        stage = item["stage"]
        if not isinstance(stage, str) or not stage.isidentifier() or len(stage) > 64:
            raise ValueError("Invalid project stage")
        last = stage
        if stage == "queued":
            job = item["job"]
            if not isinstance(job, str) or not job:
                raise ValueError("Missing journal job ID")
    return kind, last, job, False


def _action_state(root):
    """Never infer an action's outcome just because a later entry is present."""
    log = root / "actions.jsonl"
    if (
        log.is_symlink()
        or not log.is_file()
        or log.stat().st_nlink != 1
        or log.stat().st_size > 2_000_000
    ):
        return {"state": "unavailable"}
    pending = None
    last = None
    for line in log.read_bytes().splitlines(keepends=True):
        if not line.endswith(b"\n"):
            return {"state": "uncertain", "tool": pending[1] if pending else None}
        try:
            _, provider, tool, state = json.loads(line)
        except (ValueError, TypeError):
            return {"state": "uncertain"}
        if not isinstance(tool, str) or not tool.isidentifier() or len(tool) > 100:
            return {"state": "uncertain"}
        if pending is None and state == "started":
            pending = (provider, tool)
        elif pending == (provider, tool) and state == "returned":
            last = tool
            pending = None
        else:
            return {"state": "uncertain", "tool": pending[1] if pending else tool}
    if pending:
        return {"state": "uncertain", "tool": pending[1]}
    return {"state": "returned", "tool": last} if last else {"state": "unavailable"}


def project_pass_status(working: str = "", request_id: str = "") -> dict:
    """Find the last ten mixer or arrangement sessions, or check a saved Edit.band by working path or project request_id after disconnection. Never opens GarageBand, edits files, submits a job or resumes transport."""
    from jobs import check_source, database, production_spec, review_status
    from projects import local

    if request_id:
        if working:
            raise ValueError("Choose a working copy or project request ID")
        working = _project_request(request_id)
        if not working:
            return {"found": False, "automatic_replay": False}
        if str(local(working)) != working:
            raise ValueError("Registered project path changed")
    sessions = local() / "LGMS-Sessions"
    if sessions.is_symlink():
        raise ValueError("Unexpected session location")
    if not working:
        recent = []
        if sessions.is_dir():
            for root in sessions.iterdir():
                if root.is_symlink() or not root.is_dir():
                    continue
                for name in ("Mixer.jsonl", "ArrangementPass.jsonl"):
                    path = root / name
                    if path.is_file() and not path.is_symlink():
                        recent.append(
                            (path.stat().st_mtime_ns, str(root / "Edit.band"))
                        )
                        break
        return {
            "working_copies": [p for _, p in sorted(recent, reverse=True)[:10]],
            "automatic_replay": False,
        }
    work = local(working)
    if work.parent.parent != sessions or work.name != "Edit.band":
        raise ValueError("Select the session Edit.band")
    root = work.parent
    with writer_lock():
        missing = bool(request_id) and not any(
            path.exists() or path.is_symlink()
            for path in (root / "Mixer.jsonl", root / "ArrangementPass.jsonl")
        )
        if missing:
            kind, last, logged, torn = None, None, None, False
        else:
            kind, last, logged, torn = _pass_journal(root)
        with database() as db:
            rows = db.execute(
                "SELECT * FROM jobs WHERE source=? AND sha LIKE 'pass:%'",
                (str(root / "Edited.wav"),),
            ).fetchall()
        matches = []
        for row in rows:
            spec = production_spec(row)
            if missing:
                # A missing journal conveys no information about provider success.
                # Only trust a queue record pinned to this exact session's exports.
                kinds = [k for k in ("mixer", "arrangement") if k in spec]
                if (
                    len(kinds) != 1
                    or "project_identity" not in spec
                    or spec["paths"].get("source") != str(root / "Edited.wav")
                    or spec["paths"].get("baseline") != str(root / "Baseline.wav")
                ):
                    raise ValueError("Cannot link production to this project request")
                kind = kinds[0]
                matches.append((row, spec))
            elif kind in spec:
                matches.append((row, spec))
        if len(matches) > 1 or (
            logged and (not matches or matches[0][0]["id"] != logged)
        ):
            raise ValueError(
                "Conflicting queue and journal records. Inspect locally before retrying"
            )
        result = {
            **({"found": True, "working": working, "existing": True} if request_id else {}),
            "kind": kind,
            "last_stage": last,
            "provider_log": _action_state(root),
            "partial_journal_line": torn,
            "journal_missing": missing,
            "automatic_replay": False,
            "job": None,
            "release_approved": False,
        }
        if not matches:
            if missing:
                return {
                    **result,
                    "handoff": "unconfirmed",
                    "inputs_verified": False,
                    "next": "inspect_project_and_exports",
                }
            snapshot_state = verify_session(str(work))
            return {
                **result,
                "saved_change": snapshot_state["changed"],
                "next": "inspect_project_and_exports",
                "handoff": "unconfirmed",
            }
        row, spec = matches[0]
        status = review_status(row["id"])
        result.update(
            job=row["id"],
            state=status["state"],
            worker_stage=status["stage"],
            handoff="confirmed" if logged else "recovered_from_queue",
            project_pinned="project_identity" in spec,
            recorded_manifest_sha256=status["recorded_manifest_sha256"],
        )
        try:
            check_source(row)
            if "project_identity" not in spec and (
                not verify_session(str(work))["changed"]
                or fingerprint(work) != spec[kind]["working_sha256"]
            ):
                raise ValueError("Saved copy changed")
        except (ValueError, OSError, KeyError, TypeError):
            archived = status["state"] == "complete" and status["recorded_manifest_sha256"]
            return {
                **result,
                "inputs_verified": False,
                "next": "verify_delivery" if archived else "inspect_project_and_exports",
            }
        return {
            **result,
            "inputs_verified": True,
            "next": "review_result"
            if status["state"] == "complete"
            else "review_status",
        }
