"""Verified GarageBand package snapshots. Never edit or restore over the source."""
import hashlib
import json
import os
import shutil
import subprocess
import uuid
from pathlib import Path


def local(path="."):
    root = Path(os.environ.get("LGMS_AUDIO_ROOT", "~/Music")).expanduser().resolve(strict=True)
    target = (root / Path(path).expanduser()).resolve()
    if not target.is_relative_to(root):
        raise ValueError("Outside audio root")
    return target


def media(path):
    if (local() / Path(path).expanduser()).is_symlink():
        raise ValueError("Refusing media symlink")
    target = local(path)
    if any(p.lower().endswith(".band") for p in target.parts):
        raise ValueError("Use a standalone export outside project packages")
    return target


def fingerprint(folder):
    if not folder.is_dir() or folder.suffix.lower() != ".band":
        raise ValueError("Expected a GarageBand package")
    digest = hashlib.sha256()
    count = 0
    for path in sorted(folder.rglob("*")):
        if path.is_symlink() or not (path.is_file() or path.is_dir()):
            raise ValueError("Unsupported link or special file in project")
        if path.is_file():
            count += 1
            digest.update(os.fsencode(path.relative_to(folder)) + b"\0")
            with path.open("rb") as stream:
                digest.update(hashlib.file_digest(stream, "sha256").digest())
    if not count:
        raise ValueError("Empty package")
    return digest.hexdigest()


def snapshot(project: str) -> dict:
    """With project saved and closed, create verified backup and new editing copy."""
    src = local(project)
    if any(p.suffix.lower() == ".band" for p in src.parents):
        raise ValueError("Nested package")
    before = fingerprint(src)
    sessions = local() / "LGMS-Sessions"
    if sessions.is_symlink() or any(p.suffix.lower() in (".band", ".logicx") for p in sessions.parents):
        raise ValueError("Invalid session location")
    directory = sessions / uuid.uuid4().hex
    if directory.is_relative_to(src):
        raise ValueError("Invalid session directory")
    directory.mkdir(mode=0o700, parents=True)
    backup, work = directory / "Backup.band", directory / "Edit.band"
    for dest in (backup, work):
        shutil.copytree(src, dest, symlinks=True)
        if fingerprint(dest) != before:
            raise ValueError("Copy verification failed")
    if fingerprint(src) != before:
        raise ValueError("Source changed during snapshot")
    record = {"source": str(src), "sha256": before}
    (directory / "snapshot.json").write_text(json.dumps(record))
    return {"backup": str(backup), "working": str(work), "sha256": before}


def verify_session(working: str) -> dict:
    """Verify source and backup, and report whether the working package changed."""
    identity = session_identity(working)
    return {"verified": True, "changed": identity["working_sha256"] != identity["source_sha256"]}


def session_identity(working):
    """Read a saved editing session and bind its verified packages to the snapshot."""
    work = local(working)
    if work.name != "Edit.band" or work.parent.parent != local("LGMS-Sessions"):
        raise ValueError("Expected a studio editing copy")
    path = work.parent / "snapshot.json"
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 65536:
        raise ValueError("Invalid project snapshot")
    raw = path.read_bytes()
    data = json.loads(raw)
    source = local(data["source"])
    if str(source) != data["source"]:
        raise ValueError("Original location changed")
    for package in (source, work.parent / "Backup.band"):
        if package.is_symlink() or fingerprint(package) != data["sha256"]:
            raise ValueError("Original or backup changed")
    current = fingerprint(work)
    if path.read_bytes() != raw:
        raise ValueError("Snapshot changed during verification")
    return {"snapshot_sha256": hashlib.sha256(raw).hexdigest(),
            "source_sha256": data["sha256"], "working_sha256": current}


def front():
    script = '''tell application "GarageBand"
        if (count documents) is 0 then return ""
        if (count documents) is not 1 then error "Close other projects"
        return path of document 1 as text
    end tell'''
    path = subprocess.check_output(["/usr/bin/osascript", "-e", script],
                                   text=True, timeout=15).strip()
    if path and not Path(path).is_absolute():
        raise ValueError("Cannot verify active POSIX project path")
    return Path(path).resolve() if path else None


def save_version(working: str, name: str) -> dict:
    """Copy the saved working package to a new named version. Save and close in GarageBand first."""
    if (not name.strip() or name.startswith(".") or len(name) > 96
            or any(c in "/\\:" or not c.isprintable() for c in name)):
        raise ValueError("Choose a simple version name without a path")
    work = local(working)
    verify_session(str(work))
    before = fingerprint(work)
    destination = work.parent / (name + ".band")
    # copytree creates its destination exclusively. Never replace another version.
    shutil.copytree(work, destination, symlinks=True)
    if fingerprint(destination) != before or fingerprint(work) != before:
        raise ValueError("Working copy changed during save, check version before use")
    verify_session(str(work))
    return {"version": str(destination), "sha256": before}


def inspect_reaper(project: str) -> dict:
    """Read basic REAPER RPP text metadata without following media references."""
    import shlex
    path = media(project)
    if path.suffix.lower() != ".rpp" or not path.is_file() or path.stat().st_size > 16*1024*1024:
        raise ValueError("Choose a local text RPP project up to 16 MB")
    stack = []
    tracks = items = roots = 0
    tempo = None
    with path.open(encoding="utf-8-sig") as stream:
        for raw in stream:
            line = raw.strip()
            if not line:
                continue
            key = line.split(maxsplit=1)[0]
            if key.startswith("<"):
                if not stack and key != "<REAPER_PROJECT":
                    raise ValueError("Missing project header")
                roots += not stack
                tracks += key == "<TRACK" and len(stack) == 1
                items += key == "<ITEM" and stack[-1:] == ["<TRACK"]
                stack.append(key)
            elif line == ">":
                if not stack:
                    raise ValueError("Unexpected closing tag")
                stack.pop()
            elif not stack:
                raise ValueError("Expected project header")
            elif key == "TEMPO" and len(stack) == 1:
                tempo = float(shlex.split(line)[1])
                if not 0 < tempo < 10000:
                    raise ValueError("Invalid tempo")
    if stack or roots != 1:
        raise ValueError("Incomplete project")
    return {"tracks": tracks, "items": items, "bpm": tempo}


def require_saved(work):
    """Fail closed if the open copy's modified flag or identity cannot be checked."""
    script = '''tell application "GarageBand"
        if (count documents) is not 1 then error "Expected one document"
        if modified of document 1 is not false then error "Save the working copy first"
        return path of document 1 as text
    end tell'''
    try:
        path = subprocess.check_output(["/usr/bin/osascript", "-e", script],
                                       text=True, timeout=15, stderr=subprocess.PIPE).strip()
    except (OSError, subprocess.SubprocessError) as exc:
        raise ValueError("Cannot confirm saved copy. Save it and check Automation") from exc
    if not Path(path).is_absolute() or Path(path).resolve() != work:
        raise ValueError("Expected the saved working copy")
