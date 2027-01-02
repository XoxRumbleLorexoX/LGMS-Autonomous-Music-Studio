"""Owner-local request IDs for retrying a queue call after a lost response."""

import fcntl
import hashlib
import json
import os
import re
from contextlib import contextmanager


def schema(db):
    db.execute("""CREATE TABLE IF NOT EXISTS submissions(
        token TEXT PRIMARY KEY, operation TEXT NOT NULL, arguments TEXT NOT NULL,
        job TEXT NOT NULL REFERENCES jobs(id), preparation TEXT)""")


def _token(request_id):
    if not isinstance(request_id, str) or not re.fullmatch(
        r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,127}", request_id
    ):
        raise ValueError(
            "Use 1–128 letters, digits, dots, underscores or hyphens starting with a letter or digit"
        )
    return hashlib.sha256(request_id.encode()).hexdigest()


def _read(db, token, expected=None):
    row = db.execute(
        """SELECT s.*,j.state,j.stage FROM submissions s
        LEFT JOIN jobs j ON j.id=s.job WHERE s.token=?""",
        (token,),
    ).fetchone()
    if row is None:
        return None
    if row["state"] is None:
        raise ValueError("The recorded job is unavailable")
    if expected and (row["operation"], row["arguments"]) != expected:
        raise ValueError("Request ID already used with different instructions")
    return row


def submission_status(request_id: str) -> dict:
    """Look up a committed request in the current audio root. No job is created or resumed."""
    from jobs import database

    token = _token(request_id)
    with database() as db:
        row = _read(db, token)
    if not row:
        return {"found": False}
    return {
        "found": True,
        **{k: row[k] for k in ("operation", "job", "state", "stage")},
    }


@contextmanager
def submission(operation, arguments):
    """Serialise matching preparations without holding a queue transaction during DSP."""
    from jobs import database, state_dir, stopped

    request_id = arguments["request_id"]
    if request_id == "":
        yield None, None
        return
    token = _token(request_id)
    signature = hashlib.sha256(
        json.dumps(arguments, allow_nan=False, sort_keys=True).encode()
    ).hexdigest()
    lock_path = state_dir() / ("submit-" + token + ".lock")
    with open(
        lock_path, "a", opener=lambda p, flags: os.open(p, flags | os.O_NOFOLLOW, 0o600)
    ) as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise ValueError(
                "Request in progress. Retry with the same request ID."
            ) from exc
        with database() as db:
            row = _read(db, token, (operation, signature))
            if row is None and stopped(db):
                raise ValueError("Worker stopped locally")
        if row:
            response = {"job": row["job"], "existing": True, "state": row["state"]}
            if row["preparation"] is not None:
                response = {**json.loads(row["preparation"]), "production": response}
            yield None, response
        else:
            yield (token, operation, signature), None


def remember(db, request, job, preparation):
    if request:
        db.execute(
            "INSERT INTO submissions(token,operation,arguments,job,preparation) VALUES(?,?,?,?,?)",
            (
                *request,
                job,
                json.dumps(preparation, allow_nan=False)
                if preparation is not None
                else None,
            ),
        )
