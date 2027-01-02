"""Optional per-user check for the public LGMS branch. Never install or fetch files."""

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import startup
from update_studio import BRANCH

LABEL = "studio.lgms.update-check"
SCRIPT = Path(__file__).resolve()
REMOTE = "https://github.com/XoxRumbleLorexoX/LGMS-Autonomous-Music-Studio.git"
REF = "refs/heads/" + BRANCH
DAY = 86400


def plan():
    return {
        "Label": LABEL,
        "ProgramArguments": [sys.executable, str(SCRIPT), "login"],
        "RunAtLoad": True,
        "StartInterval": DAY,
        "KeepAlive": False,
        "ProcessType": "Background",
    }


def cache():
    key = hashlib.sha256(os.fsencode(SCRIPT)).hexdigest()
    folder = Path.home() / "Library/Caches/LGMS" / key
    if folder.resolve() != folder:
        raise ValueError("Linked cache directory")
    return folder / "revision.json"


def remote_revision():
    # Query outside the working tree without user Git config or authentication.
    with tempfile.TemporaryDirectory() as tmp:
        result = subprocess.run(
            [
                "git",
                "-c",
                "credential.helper=",
                "ls-remote",
                "--exit-code",
                REMOTE,
                REF,
            ],
            cwd=tmp,
            timeout=20,
            check=True,
            capture_output=True,
            text=True,
            env={
                "PATH": "/usr/bin:/bin",
                "HOME": tmp,
                "GIT_CONFIG_NOSYSTEM": "1",
                "GIT_TERMINAL_PROMPT": "0",
            },
        )
    revision, ref = result.stdout.split()
    if ref != REF or not re.fullmatch("[a-f0-9]{40}", revision):
        raise ValueError("Invalid branch response")
    return revision


def login():
    if startup.read_config(LABEL, SCRIPT) != plan():
        raise ValueError("Update check disabled or changed")
    try:
        revision = remote_revision()
    except (ValueError, OSError, subprocess.SubprocessError):
        revision = None
    path = cache()
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as out:
        json.dump({"checked": int(time.time()), "revision": revision}, out)
    os.replace(out.name, path)
    return "checked" if revision else "unavailable"


def status(current):
    """Local only. Never infer ancestry or installability from a different SHA."""
    try:
        config = startup.read_config(LABEL, SCRIPT)
        if config is None:
            return {"state": "disabled"}
        expected = plan()
        # Desktop launches python3 while the command line normally uses python.
        interpreter = Path(config["ProgramArguments"][0])
        if interpreter.parent == Path(sys.executable).parent and interpreter.samefile(
            sys.executable
        ):
            expected["ProgramArguments"][0] = str(interpreter)
        if config != expected:
            return {"state": "configuration_changed"}
        path = cache()
        if path.is_symlink():
            raise ValueError("Linked receipt")
        if not path.exists():
            return {"state": "pending"}
        info = path.stat()
        if (
            info.st_uid != os.getuid()
            or info.st_mode & 0o077
            or info.st_size > 256
            or not path.is_file()
        ):
            raise ValueError("Invalid receipt")
        data = json.loads(path.read_text())
        checked = data["checked"]
        revision = data["revision"]
        if type(checked) is not int or checked > time.time():
            raise ValueError("Invalid timestamp")
        if revision is not None and not re.fullmatch("[a-f0-9]{40}", revision):
            raise ValueError("Invalid revision")
        state = "unknown"
        if time.time() - checked > 2 * DAY:
            state = "stale"
        elif revision is None:
            state = "unavailable"
        elif current:
            state = "same" if current == revision else "different"
        return {"state": state, "checked_unix": checked, "remote_revision": revision}
    except (
        OSError,
        ValueError,
        TypeError,
        KeyError,
        startup.plistlib.InvalidFileException,
    ):
        return {"state": "invalid"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "action", choices=["preview", "enable", "disable", "login", "status"]
    )
    action = parser.parse_args().action
    if action == "preview":
        print(REMOTE, REF, json.dumps(plan(), indent=2))
        return
    if sys.platform != "darwin" or os.getuid() == 0:
        raise SystemExit("Run as the local Mac user without sudo")
    if action == "enable":
        print(startup.install(plan(), LABEL, SCRIPT))
    elif action == "disable":
        print(startup.disable(LABEL, SCRIPT))
    elif action == "login":
        print(login())
    else:
        from studio import checkout_revision

        print(json.dumps(status(checkout_revision()), indent=2))


if __name__ == "__main__":
    main()
