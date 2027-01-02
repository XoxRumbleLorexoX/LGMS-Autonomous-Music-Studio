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


async def mix_pass(project, tracks, target, config, front, dispatch):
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
    health = await asyncio.to_thread(queue_health)
    if health["emergency_stop"] is not False:
        raise RuntimeError("Review queue stopped or unavailable")
    if await asyncio.to_thread(front) is not None:
        raise ValueError("Close open projects before starting")
    session = await asyncio.to_thread(snapshot, project)
    work = Path(session["working"])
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
