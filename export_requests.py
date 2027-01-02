"""Durable, non-replaying receipts for direct GarageBand export tools."""
import asyncio
import hashlib
import json
import time
from pathlib import Path

from bounce import digest
from jobs import database
from delivery_inventory import _review_files, _json
from projects import media, session_identity
from project_stop import ProjectStopped, project_run
from submissions import _token


def _read(token, signature=None):
    with database() as db:
        db.execute("""CREATE TABLE IF NOT EXISTS export_requests(
            token TEXT PRIMARY KEY, signature TEXT NOT NULL, kind TEXT NOT NULL,
            working TEXT NOT NULL, identity TEXT NOT NULL, stage TEXT NOT NULL,
            files TEXT NOT NULL, updated REAL NOT NULL)""")
        db.execute("""CREATE TABLE IF NOT EXISTS export_stops(
            token TEXT PRIMARY KEY, boundary TEXT NOT NULL, stopped_at REAL NOT NULL)""")
        row = db.execute("""SELECT e.*,s.boundary,s.stopped_at FROM export_requests e
                            LEFT JOIN export_stops s ON s.token=e.token
                            WHERE e.token=?""", (token,)).fetchone()
    if row and signature is not None and signature != row["signature"]:
        raise ValueError("Export request ID already used with different instructions")
    return row


def _files(work, paths):
    result = {}
    for path in paths:
        item = media(path)
        if item != Path(path) or not item.is_relative_to(Path(work).parent) or not item.is_file() or item.stat().st_nlink != 1:
            raise ValueError("Expected a regular file in the export session")
        result[str(item)] = digest(item)
    return result


def export_request_status(request_id: str) -> dict:
    """Inspect a direct project audition, production or master request without opening GarageBand.
    A pending stage may still be running. Never retry by changing IDs without inspecting the session.
    """
    row = _read(_token(request_id))
    if not row:
        return {"found": False}
    work = row["working"]
    files = json.loads(row["files"])
    try:
        ok = (session_identity(work) == json.loads(row["identity"])
              and _files(work, files) == files)
    except (OSError, ValueError, KeyError, TypeError):
        ok = False
    return {"found": True, "tool": row["kind"], "working": work,
            "stage": row["stage"], "updated": row["updated"], "files": files,
            "stopped_before": row["boundary"], "stopped_at": row["stopped_at"],
            "evidence_intact": ok, "completed": ok and row["stage"] == "finished",
            "release_approved": False}


class ExportReceipt:
    def __init__(self, kind, arguments):
        self.kind = kind
        self.bound = False
        self.token = _token(arguments["request_id"])
        payload = json.dumps([kind, arguments], sort_keys=True, allow_nan=False)
        self.signature = hashlib.sha256(payload.encode()).hexdigest()

    def check_unused(self):
        if _read(self.token, self.signature):
            raise ValueError("Request already started. Check export_request_status")

    def begin(self, work):
        # Commit before dispatch. A concurrent duplicate can never pass the insert.
        identity = json.dumps(session_identity(work))
        with database() as db:
            cursor = db.execute(
                "INSERT OR IGNORE INTO export_requests VALUES(?,?,?,?,?,?,?,?)",
                (self.token, self.signature, self.kind, str(work), identity,
                 "dispatch_pending", "{}", time.time()))
            if cursor.rowcount != 1:
                raise ValueError("Request already started. Check export_request_status")

        self.bound = True

    def record_stop(self, boundary):
        if self.bound:
            with database() as db:
                db.execute("INSERT INTO export_stops VALUES(?,?,?)",
                           (self.token, boundary, time.time()))

    def save(self, stage, paths, expected_hashes=None):
        row = _read(self.token, self.signature)
        expected = {
            "bounce_saved": "dispatch_pending",
            "review_saved": "bounce_saved",
            "held": "bounce_saved",
            "audio_saved": "review_saved",
            "finished": "audio_saved" if self.kind == "project_production_pass" else "bounce_saved",
        }[stage]
        work = row["working"]
        prior = json.loads(row["files"])
        files = _files(work, [*prior, *paths])
        if any(files.get(str(p)) != sha for p, sha in (expected_hashes or {}).items()):
            raise ValueError("Export does not match its render checksums")
        if (session_identity(work) != json.loads(row["identity"])
                or any(files[p] != checksum for p, checksum in prior.items())):
            raise ValueError("Export session or bounce changed")
        with database() as db:
            cursor = db.execute(
                """UPDATE export_requests SET stage=?, files=?, updated=?
                   WHERE token=? AND signature=? AND stage=?""",
                (stage, json.dumps(files), time.time(), self.token, self.signature, expected))
            if cursor.rowcount != 1:
                raise ValueError("Export checkpoint changed")


def production_pin(request_id):
    """Recover the original manifest hash even if the session has since moved."""
    row = _read(_token(request_id))
    if (not row or row["kind"] != "project_production_pass"
            or row["stage"] not in ("audio_saved", "finished")):
        raise ValueError("No saved production delivery for this export request")
    matches = [(Path(path), sha) for path, sha in json.loads(row["files"]).items()
               if Path(path).name == "Production.json"]
    if len(matches) != 1:
        raise ValueError("Missing or ambiguous production manifest")
    return matches[0]


def checkpoint_review(receipt, result, stage, extra=None):
    review = media(result["folder"])
    manifest = review / "Review.json"
    sha = digest(manifest)
    if result.get("manifest_sha256", sha) != sha:
        raise ValueError("Master review changed before checkpoint")
    record = _json(review, "Review.json")
    row = _read(receipt.token, receipt.signature)
    if list(json.loads(row["files"]).values()) != [record["input_sha256"]]:
        raise ValueError("Review does not match the exported bounce")
    expected = {review / name: value for name, value in _review_files(record).items()}
    expected[manifest] = sha
    expected.update(extra or {})
    receipt.save(stage, expected, expected)


def checkpoint_audio(receipt, production):
    root = media(production["folder"])
    sha = production["delivery"]["manifest_sha256"]
    path = root / "Production.json"
    if digest(path) != sha:
        raise ValueError("Production manifest changed")
    report = _json(root, "Production.json")
    expected = {root / name: info["sha256"]
                for name, info in report["delivery"]["files"].items()}
    expected[path] = sha
    receipt.save("audio_saved", expected, expected)


def _finish(receipt, result):
    if "master" in result:
        master = result["master"]
        held = master["decision"] == "held"
        extra = {} if held else {master["output"]: master["output_sha256"]}
        return checkpoint_review(receipt, master["review"], "held" if held else "finished", extra)
    elif "production" not in result:
        return checkpoint_review(receipt, result["audition"], "finished")
    else:
        expected = {}
        sketch = result.get("arrangement", {}).get("sketch")
        if sketch:
            path = media(sketch["evidence"])
            sha = digest(path)
            data = _json(path.parent, "Arrangement.json")
            expected[path] = sha
            expected[sketch["output"]] = data["midi_sha256"]
            if "alternative" in data:
                expected[sketch["alternative"]] = data["alternative"]["midi_sha256"]
    receipt.save("finished", expected, expected)


async def run_export(kind, arguments, start):
    request_id = arguments["request_id"]
    if not request_id:
        async with project_run():
            return await start(None)
    receipt = ExportReceipt(kind, arguments)
    if await asyncio.to_thread(_read, receipt.token, receipt.signature):
        return await asyncio.to_thread(export_request_status, request_id)
    async with project_run():
        try:
            result = await start(receipt)
        except ProjectStopped as exc:
            await asyncio.to_thread(receipt.record_stop, exc.stage)
            raise
    await asyncio.to_thread(_finish, receipt, result)
    return result
