"""Durable, non-replaying receipts for direct GarageBand export tools."""
import asyncio
import hashlib
import json
import time
from pathlib import Path

from bounce import digest
from jobs import database
from projects import media, session_identity
from submissions import _token


def _read(token, signature=None):
    with database() as db:
        db.execute("""CREATE TABLE IF NOT EXISTS export_requests(
            token TEXT PRIMARY KEY, signature TEXT NOT NULL, kind TEXT NOT NULL,
            working TEXT NOT NULL, identity TEXT NOT NULL, stage TEXT NOT NULL,
            files TEXT NOT NULL, updated REAL NOT NULL)""")
        row = db.execute("SELECT * FROM export_requests WHERE token=?", (token,)).fetchone()
    if row and signature is not None and signature != row["signature"]:
        raise ValueError("Export request ID already used with different instructions")
    return row


def _files(work, paths):
    result = {}
    for path in paths:
        item = media(path)
        if item != Path(path) or not item.is_relative_to(Path(work).parent) or not item.is_file():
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
            "evidence_intact": ok, "completed": ok and row["stage"] == "finished",
            "release_approved": False}


class ExportReceipt:
    def __init__(self, kind, arguments):
        self.kind = kind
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

    def save(self, stage, paths):
        row = _read(self.token, self.signature)
        expected = {"bounce_saved": "dispatch_pending", "finished": "bounce_saved"}[stage]
        work = row["working"]
        prior = json.loads(row["files"])
        files = _files(work, [*prior, *paths])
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


def _finish(receipt, result):
    paths = []
    if "master" in result:
        master = result["master"]
        if digest(media(master["output"])) != master["output_sha256"]:
            raise ValueError("Master changed")
        paths.append(master["output"])
    else:
        review = Path(result["audition"]["folder"])
        paths.extend([review / "Review.json", review / "Premaster.wav", review / "Candidate.wav"])
        paths.extend(review.glob("*.wav"))
        if "production" in result:
            production = result["production"]
            paths.extend([Path(production["folder"]) / "Production.json",
                          production["report"], production["retained"]])
    receipt.save("finished", dict.fromkeys(paths))


async def run_export(kind, arguments, start):
    request_id = arguments["request_id"]
    if not request_id:
        return await start(None)
    receipt = ExportReceipt(kind, arguments)
    if await asyncio.to_thread(_read, receipt.token, receipt.signature):
        return await asyncio.to_thread(export_request_status, request_id)
    result = await start(receipt)
    await asyncio.to_thread(_finish, receipt, result)
    return result
