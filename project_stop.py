"""Cooperative stop boundaries for multi-stage GarageBand requests."""
import asyncio
import sqlite3
from contextlib import asynccontextmanager, closing
from contextvars import ContextVar


_active = ContextVar("lgms_project_run", default=None)


class ProjectStopped(RuntimeError):
    def __init__(self, stage):
        self.stage = stage
        super().__init__(f"Project stopped before {stage}. Inspect the working copy before retrying.")


def _epoch(db, stage):
    values = dict(db.execute(
        "SELECT key, value FROM settings WHERE key IN ('stop','project_stop_epoch')"
    ))
    if values.get("stop", 0) != 0:
        raise ProjectStopped(stage)
    epoch = values.get("project_stop_epoch", 0)
    if type(epoch) is not int or epoch < 0:
        raise RuntimeError("Invalid project stop counter")
    return epoch


def _read(stage):
    from jobs import state_dir

    root = state_dir(create=False)
    path = root / "reviews.sqlite"
    if root.is_symlink() or path.is_symlink():
        raise RuntimeError("Linked project queue")
    if not path.exists():
        return path, 0
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=2)) as db:
        return path, _epoch(db, stage)


@asynccontextmanager
async def project_run():
    """Keep a per-call stop counter across awaits and asyncio.to_thread boundaries."""
    token = _active.set(await asyncio.to_thread(_read, "project startup"))
    try:
        yield
    finally:
        _active.reset(token)


def checkpoint(stage, *, db=None):
    """An in-flight operation cannot continue after a stop, even after a local reset."""
    start = _active.get()
    if start is None:
        return
    if db is None:
        current = _read(stage)
    else:
        from jobs import state_dir

        current = state_dir(create=False) / "reviews.sqlite", _epoch(db, stage)
    if current != start:
        raise ProjectStopped(stage)
