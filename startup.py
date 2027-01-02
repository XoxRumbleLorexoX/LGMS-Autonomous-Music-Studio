"""Owner-only, next-login startup for the local LGMS queue. Never invoked by MCP."""

import argparse
import json
import os
import plistlib
import shutil
import sys
import tempfile
import uuid
from pathlib import Path

from projects import local

LABEL = "studio.lgms.audio-queue"
SCRIPT = Path(__file__).resolve()


def destination(label=LABEL):
    folder = Path.home() / "Library/LaunchAgents"
    if folder.resolve() != folder:
        raise ValueError("Use a local LaunchAgents directory without symlinks")
    return folder / (label + ".plist")


def plan():
    root = local()
    if not root.is_dir():
        raise ValueError("Missing audio directory")
    paths = []
    for name in ("ffmpeg", "ffprobe"):
        tool = shutil.which(name)
        if not tool or not Path(tool).is_absolute():
            raise ValueError(f"Missing absolute path for {name}")
        paths.append(str(Path(tool).parent))
    if any(os.pathsep in item for item in paths):
        raise ValueError("Unsupported executable directory")
    paths.extend(("/usr/bin", "/bin", "/usr/sbin", "/sbin"))
    return {
        "Label": LABEL,
        "ProgramArguments": [sys.executable, str(SCRIPT), "login"],
        "RunAtLoad": True,
        "KeepAlive": False,
        "ProcessType": "Background",
        "EnvironmentVariables": {
            "LGMS_AUDIO_ROOT": str(root),
            "PATH": os.pathsep.join(dict.fromkeys(paths)),
        },
    }


def read_config(label=LABEL, script=SCRIPT):
    path = destination(label)
    if path.is_symlink():
        raise ValueError("Refusing linked login item")
    if not path.exists():
        return None
    info = path.stat()
    if (
        not path.is_file()
        or info.st_uid != os.getuid()
        or info.st_mode & 0o077
        or info.st_size > 16384
    ):
        raise ValueError("Unexpected login item ownership, mode or size")
    config = plistlib.loads(path.read_bytes())
    if (
        not isinstance(config, dict)
        or config.get("Label") != label
        or not isinstance(config.get("ProgramArguments"), list)
        or config["ProgramArguments"][1:] != [str(script), "login"]
    ):
        raise ValueError("Unrecognised login item. Inspect it locally")
    return config


def enable():
    return install(plan())


def install(config, label=LABEL, script=SCRIPT):
    path = destination(label)
    existing = read_config(label, script)
    if existing is not None:
        if existing != config:
            raise ValueError(
                "Different configuration exists. Check status before disabling it"
            )
        return "already configured"
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.NamedTemporaryFile(dir=path.parent) as staging:
        plistlib.dump(config, staging)
        staging.flush()
        os.fsync(staging.fileno())
        os.link(staging.name, path)
    return "configured for next login"


def disable(label=LABEL, script=SCRIPT):
    if read_config(label, script) is None:
        return "already disabled"
    backup = Path.home() / "Library/Application Support/LGMS/Disabled"
    backup.mkdir(parents=True, exist_ok=True, mode=0o700)
    target = backup / f"{label}-{uuid.uuid4().hex}.plist"
    destination(label).rename(target)
    return f"Disabled for future logins. Previous configuration saved in {target}"


def login():
    config = read_config()
    if not config or config != plan():
        raise ValueError("Login configuration missing or changed")
    import jobs

    with jobs.database() as db:
        if jobs.stopped(db):
            return "emergency stop remains active"
        if jobs.worker_locked():
            return "worker already running"
    jobs.worker(watch=True)
    return "worker stopped"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "action", choices=["preview", "enable", "disable", "status", "login"]
    )
    args = parser.parse_args()
    if args.action == "preview":
        print(plistlib.dumps(plan()).decode())
        return
    if sys.platform != "darwin" or os.getuid() == 0:
        raise SystemExit("Run as the local Mac user without sudo")
    if args.action == "status":
        print(
            json.dumps(
                {"file": str(destination()), "configuration": read_config()}, indent=2
            )
        )
    else:
        print({"enable": enable, "disable": disable, "login": login}[args.action]())


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, plistlib.InvalidFileException) as exc:
        raise SystemExit(str(exc)) from exc
