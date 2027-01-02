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


def restore_inputs(
    job: str, delivery_folder: str = "", include_session: bool = False
) -> dict:
    """Copy verified WAV backups into a new private folder. For completed jobs with a recorded manifest hash, optionally supply the moved delivery_folder or include_session to restore and replay the retained editable LGMS session. Never replace originals or rebind jobs."""
    from jobs import database, folder, get, production_spec

    with database() as db:
        row = get(db, job)
    spec = production_spec(row)
    if not spec or spec.get("report_version", 0) < 3:
        raise ValueError("Job has no registered WAV backups")
    parent = media(delivery_folder) if delivery_folder else folder(row)
    if media(parent) != parent:
        raise ValueError("Backup directory moved")
    archived = bool(delivery_folder or include_session)
    if archived:
        from delivery_inventory import verify_delivery

        receipt = verify_delivery(str(parent), job=job)
    hashes = spec["hashes"]
    inputs = verify_inputs(parent / "Inputs", hashes)
    required = sum(p.stat().st_size for p in inputs.values())
    if include_session:
        from stem_session import NAME, bundle_files, copy_bundle, pin_bundle

        if not receipt.get("stem_session"):
            raise ValueError("No retained editable stem session")
        session = parent / receipt["stem_session"]
        mix, bundle = pin_bundle(session, receipt["stem_session_sha256"])
        members = bundle_files(bundle, bundle["mix_sha256"])
        required += sum((mix.parent / Path(n).name).stat().st_size for n in members)
    base = parent if parent == media(".") else media(parent.parent)
    if shutil.disk_usage(base).free < required + 2000000:
        raise ValueError("Insufficient space for backup recovery")
    recovered = Path(tempfile.mkdtemp(prefix="LGMS-Restored-", dir=base))
    files = snapshot_inputs(recovered, inputs, hashes)
    result = {
        "files": {k: str(p) for k, p in files.items()},
        "sha256": hashes,
        "release_approved": False,
    }
    if archived:
        result["manifest_sha256"] = receipt["manifest_sha256"]
    if include_session:
        copy_bundle(recovered, mix, bundle, bundle["mix_sha256"], lambda stage: None)
        result.update(
            session=str(recovered / "Editable" / NAME),
            session_sha256=bundle["session_sha256"],
            mix_sha256=bundle["mix_sha256"],
        )
    return result
