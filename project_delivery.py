"""Local, portable copies of the saved GarageBand sessions behind project bounces."""

import shutil
from pathlib import Path

from projects import fingerprint, local, session_identity, snapshot

PACKAGES = {"Backup.band": "source_sha256", "Edit.band": "working_sha256"}


def _measure(package, archived):
    if package.resolve() != package or not package.is_dir():
        raise ValueError("Missing or linked GarageBand package")
    size = count = 0
    for path in package.rglob("*"):
        if path.is_symlink():
            raise ValueError("Linked GarageBand asset")
        if path.is_dir():
            continue
        if not path.is_file() or (archived and path.stat().st_nlink != 1):
            raise ValueError("Unsupported GarageBand asset")
        size += path.stat().st_size
        count += 1
    return count, size


def save_projects(root, identity, checkpoint):
    session = root.parent
    if session_identity(session / "Edit.band") != identity:
        raise ValueError("Project session changed before archive")
    required = sum(_measure(session / name, False)[1] for name in PACKAGES)
    if shutil.disk_usage(root).free < required + 16 * 1024**2:
        raise ValueError("Insufficient space for verified GarageBand project copies")
    destination = root / "GarageBand"
    destination.mkdir(mode=0o700)
    for name, key in PACKAGES.items():
        checkpoint("archive_original" if name == "Backup.band" else "archive_edit")
        package = destination / name
        shutil.copytree(session / name, package, symlinks=True)
        if fingerprint(package) != identity[key]:
            raise ValueError("GarageBand copy differs from saved project")
    if session_identity(session / "Edit.band") != identity:
        raise ValueError("Project session changed during archive")


def verify_projects(root, report, retained):
    identity = report["project_identity"]
    edits = [report[k] for k in ("mixer", "arrangement") if k in report]
    if (
        len(edits) != 1
        or set(report["input_backups"]) != {"source", "baseline"}
        or any(edits[0].get(k) != identity[k] for k in PACKAGES.values())
        or identity["working_sha256"] == identity["source_sha256"]
    ):
        raise ValueError("Project archive does not match the exported edit")
    archive = root / "GarageBand"
    if (
        archive.resolve() != archive
        or not archive.is_dir()
        or {p.name for p in archive.iterdir()} != set(PACKAGES)
    ):
        raise ValueError("Invalid GarageBand archive layout")
    packages = {}
    for name, key in PACKAGES.items():
        path = archive / name
        count, size = _measure(path, True)
        if fingerprint(path) != identity[key]:
            raise ValueError("Changed archived GarageBand project: " + name)
        packages[name] = {"sha256": identity[key], "files": count, "bytes": size}
    return {
        "packages": packages,
        "retained": "Backup.band"
        if retained == "OriginalComparison/Baseline.wav"
        else "Edit.band",
        "mastering_embedded": False,
        "garageband_playback_verified": False,
    }


def restore_delivery_project(
    folder: str = "",
    expected_sha256: str = "",
    job: str = "",
    version: str = "retained",
) -> dict:
    """Restore a verified project delivery as a new local session. Supply a completed job or the saved Production.json hash and folder. Choose retained, edited or original. No launch, overwrites or edits to the archive."""
    from delivery_inventory import verify_delivery

    if not expected_sha256 and not job:
        raise ValueError("Supply a saved manifest hash or a completed job")
    if version not in ("retained", "edited", "original"):
        raise ValueError("Choose retained, edited or original")
    receipt = verify_delivery(folder, expected_sha256, job)
    if not receipt.get("editable_project_included"):
        raise ValueError("No editable GarageBand projects in this delivery")
    project = receipt["garageband"]
    name = {
        "retained": project["retained"],
        "edited": "Edit.band",
        "original": "Backup.band",
    }[version]
    path = Path(receipt["manifest"]).parent / "GarageBand" / name
    package = project["packages"][name]
    if shutil.disk_usage(local()).free < 2 * package["bytes"] + 16 * 1024**2:
        raise ValueError("Insufficient space for a restored session and its backup")
    restored = snapshot(str(path))
    if restored["sha256"] != project["packages"][name]["sha256"]:
        raise ValueError("Archived project changed during restore")
    return {
        **restored,
        "restored_from": name,
        "manifest_sha256": receipt["manifest_sha256"],
        "garageband_opened": False,
        "release_approved": False,
    }
