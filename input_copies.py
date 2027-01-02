"""Local, byte-preserving audio snapshots. Never write to an input path."""

import os
import shutil
import tempfile
from pathlib import Path

from bounce import digest
from projects import media

ROLES = ("source", "reference", "guide", "vocal", "baseline")


def locations(root, hashes):
    if "source" not in hashes or set(hashes) - set(ROLES):
        raise ValueError("Unexpected audio input roles")
    return {k: root / (k + ".wav") for k in ROLES if k in hashes}


def verify_inputs(root, hashes):
    files = locations(root, hashes)
    for key, path in files.items():
        if (
            path.resolve() != path
            or not path.is_file()
            or path.stat().st_nlink != 1
            or digest(path) != hashes[key]
        ):
            raise ValueError("Input backup changed or missing for " + key)
    return files


def snapshot_inputs(folder, sources, hashes):
    root = folder / "Inputs"
    root.mkdir(mode=0o700)
    for key, target in locations(root, hashes).items():
        source = sources[key]
        if source.resolve() != source or not source.is_file():
            raise ValueError("Invalid production input")
        with source.open("rb") as src, target.open("xb") as dst:
            shutil.copyfileobj(src, dst)
            dst.flush()
            os.fsync(dst.fileno())
    return verify_inputs(root, hashes)


def restore_inputs(job: str) -> dict:
    """Verify a production job's WAV backups and recover them to a fresh folder, even if originals moved. Never replace existing files."""
    from jobs import database, folder, get, production_spec

    with database() as db:
        row = get(db, job)
    spec = production_spec(row)
    if not spec or spec.get("report_version", 0) < 3:
        raise ValueError("Job has no registered WAV backups")
    parent = folder(row)
    if media(parent) != parent:
        raise ValueError("Backup directory moved")
    hashes = spec["hashes"]
    inputs = verify_inputs(parent / "Inputs", hashes)
    recovered = Path(tempfile.mkdtemp(prefix="LGMS-Restored-", dir=parent.parent))
    files = snapshot_inputs(recovered, inputs, hashes)
    return {"files": {k: str(p) for k, p in files.items()}, "sha256": hashes}
