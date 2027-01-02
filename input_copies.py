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
    job: str = "",
    delivery_folder: str = "",
    include_session: bool = False,
    include_room: bool = False,
    expected_sha256: str = "",
) -> dict:
    """Recover local WAVs into a new folder using a job or delivery_folder plus a previously saved Production.json SHA-256. Optional include_session replays the editable session. Optional include_room restores room inputs and any matched previews. Never replace originals or rebind jobs."""
    from jobs import database, folder, get, production_spec

    if job:
        with database() as db:
            row = get(db, job)
        spec = production_spec(row)
        if not spec or spec.get("report_version", 0) < 3:
            raise ValueError("Job has no registered WAV backups")
        parent = media(delivery_folder) if delivery_folder else folder(row)
        hashes = spec["hashes"]
    else:
        if not delivery_folder or not expected_sha256:
            raise ValueError(
                "Supply a job or a delivery folder and independently saved manifest checksum"
            )
        parent = media(delivery_folder)
    if media(parent) != parent:
        raise ValueError("Backup directory moved")
    archived = bool(
        delivery_folder or include_session or include_room or expected_sha256
    )
    if archived:
        from delivery_inventory import verify_delivery

        receipt = verify_delivery(str(parent), expected_sha256=expected_sha256, job=job)
        hashes = receipt["verified_input_hashes"]
    inputs = verify_inputs(parent / "Inputs", hashes)
    required = sum(p.stat().st_size for p in inputs.values())
    if include_room:
        from room_delivery import assets, copy_assets

        room = receipt.get("room")
        if not room:
            raise ValueError("No archived room session in this delivery")
        required += sum((parent / name).stat().st_size for name in assets(room))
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
        result["worker_hash_checked"] = receipt["worker_hash_checked"]
    if include_room:
        result["room_files"] = copy_assets(recovered, parent / "Room", room)
        result["room"] = room
    if include_session:
        copy_bundle(recovered, mix, bundle, bundle["mix_sha256"], lambda stage: None)
        result.update(
            session=str(recovered / "Editable" / NAME),
            session_sha256=bundle["session_sha256"],
            mix_sha256=bundle["mix_sha256"],
        )
    if archived and digest(parent / "Production.json") != receipt["manifest_sha256"]:
        raise ValueError("Delivery manifest changed during restore")
    return result
