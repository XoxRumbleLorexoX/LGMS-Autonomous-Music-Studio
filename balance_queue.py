"""Durable bounded section automation after an explicitly authorised stem pass."""


def schema(db):
    db.execute("""CREATE TABLE IF NOT EXISTS balance_tasks(
        parent TEXT PRIMARY KEY REFERENCES jobs(id), state TEXT NOT NULL,
        attempts INTEGER DEFAULT 0, child TEXT UNIQUE, reason TEXT DEFAULT '')""")


def stage(db, job, pair, parent):
    if pair:
        db.execute(
            "INSERT INTO balance_tasks(parent,state) VALUES(?,'pending')", (job,)
        )
    if not parent:
        return
    # Same transaction as child creation. A concurrent pause or stop
    # invalidates the handoff without leaving a runnable child.
    if (
        db.execute(
            """UPDATE balance_tasks SET state='submitted', child=?
        WHERE parent=? AND state='pending'""",
            (job, parent),
        ).rowcount
        != 1
    ):
        raise ValueError("Balance task no longer pending")


def status(db, job):
    task = db.execute(
        """SELECT b.state,b.attempts,b.reason,b.child,j.state AS child_state
        FROM balance_tasks b LEFT JOIN jobs j ON b.child=j.id WHERE parent=?""",
        (job,),
    ).fetchone()
    if not task:
        return {}
    chain = []
    current = job
    while current:
        if current in chain or len(chain) >= 16:
            raise ValueError("Invalid balance chain")
        chain.append(current)
        link = db.execute(
            "SELECT child FROM balance_tasks WHERE parent=?", (current,)
        ).fetchone()
        current = link["child"] if link else None
    return {"auto_balance": {**dict(task), "chain": chain, "latest_job": chain[-1]}}


def control(db, job, action, stopped):
    allowed = {"pause": ("pending", "paused"), "resume": ("paused", "pending")}
    if action == "cancel":
        updated = db.execute(
            "UPDATE balance_tasks SET state='cancelled' WHERE parent=? AND state IN ('pending','paused')",
            (job,),
        )
    elif action in allowed and not (action == "resume" and stopped):
        prior, new = allowed[action]
        updated = db.execute(
            "UPDATE balance_tasks SET state=? WHERE parent=? AND state=?",
            (new, job, prior),
        )
    else:
        return None
    if updated.rowcount:
        return {"job": job, "state": "complete", **status(db, job)}
    return None


def advance():
    """Run under the sole worker lock. No transaction spans audio processing."""
    from jobs import (
        VERIFY_ERRORS,
        _heartbeat,
        _stem_revision,
        database,
        production_spec,
        stopped,
    )

    with database() as db:
        if stopped(db):
            return False
        row = db.execute("""SELECT j.*,b.attempts AS tries FROM balance_tasks b
            JOIN jobs j ON b.parent=j.id WHERE b.state='pending' AND j.state='complete'
            ORDER BY b.rowid LIMIT 1""").fetchone()
        if row is None:
            return False
        _heartbeat(db)
        job = row["id"]
        if row["tries"] >= 2:
            db.execute(
                "UPDATE balance_tasks SET state='failed',reason='Interrupted twice' WHERE parent=?",
                (job,),
            )
            return True
        db.execute(
            "UPDATE balance_tasks SET attempts=attempts+1 WHERE parent=?", (job,)
        )
    try:
        spec = production_spec(row)
        pair = spec["auto_balance"]
        origin = spec["preferences"].get("stem_revision")
        if not spec.get("stem_bundle") or (
            origin
            and (not origin.get("automatic") or origin.get("remaining_tracks") != pair)
        ):
            raise ValueError("Invalid balance request")
        outcome = _stem_revision(
            job,
            None,
            tuple(pair),
            enqueue=True,
            section_automation=True,
            automatic=True,
        )
        if "job" in outcome:
            return True
        state, reason = "skipped", outcome["reason"]
    except VERIFY_ERRORS as exc:
        state, reason = "failed", type(exc).__name__
    with database() as db:
        db.execute(
            "UPDATE balance_tasks SET state=?, reason=? WHERE parent=? AND state='pending'",
            (state, reason, job),
        )
    return True
