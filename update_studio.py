"""Fast-forward the local studio in place. Keep Desktop configuration unchanged."""

import argparse
import fcntl
import os
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path

BRANCH = "feature/mcp-federation"


def git(*args):
    return subprocess.check_output(["git", *args], text=True).strip()


@contextmanager
def idle_studio():
    from jobs import state_dir
    from roundtrip import writer_lock

    with writer_lock(), (state_dir() / "worker.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise SystemExit(
                "Worker active. Finish jobs and stop it before updating."
            ) from exc
        yield


def check_update():
    """Compare Git revisions without fetching, taking worker locks or running installation."""
    if git("branch", "--show-current") != BRANCH:
        raise SystemExit("Expected branch " + BRANCH)
    ref = "refs/heads/" + BRANCH
    local = git("rev-parse", "HEAD")
    remote, name = git("ls-remote", "--exit-code", "origin", ref).split()
    if name != ref:
        raise SystemExit("Unexpected branch response")
    print("Local revision", local)
    print("Origin revision", remote)
    if local == remote:
        print("Same commit. No source update needed.")
    else:
        print(
            "Different commits. The updater checks fast-forward eligibility before installing."
        )
    if git("status", "--porcelain"):
        print("Local changes present. Preserve them before updating.")


def update():
    if git("branch", "--show-current") != BRANCH:
        raise SystemExit("Expected branch " + BRANCH)
    if git("status", "--porcelain"):
        raise SystemExit("Preserve local changes before updating. No files changed.")
    before = git("rev-parse", "HEAD")
    with idle_studio():
        print("Previous revision", before, flush=True)
        subprocess.run(["git", "fetch", "origin", "refs/heads/" + BRANCH], check=True)
        latest = git("rev-parse", "FETCH_HEAD")
        if (
            git("rev-parse", "HEAD") != before
            or git("status", "--porcelain")
            or git("branch", "--show-current") != BRANCH
        ):
            raise SystemExit("Checkout changed during fetch. No merge attempted.")
        if subprocess.run(
            ["git", "merge-base", "--is-ancestor", before, latest], check=False
        ).returncode:
            raise SystemExit("Local history diverges. No reset or merge attempted.")
        changes = git("diff", "--name-only", before, latest).splitlines()
        if before != latest:
            subprocess.run(
                ["git", "merge", "--ff-only", "--no-overwrite-ignore", latest],
                check=True,
            )
        print("Installed source revision", latest, flush=True)
        if any(p.startswith("vendor/") for p in changes):
            print(
                "Bundled providers changed. Review SETUP.md before rebuilding compiled providers.",
                flush=True,
            )
        for args in (
            ["fetch_upstreams.py"],
            ["-m", "pip", "install", "-r", "requirements.txt"],
            ["-m", "pip", "check"],
            ["-m", "unittest", "discover"],
            ["desktop.py", "--diagnose"],
        ):
            if "unittest" in args:
                with tempfile.TemporaryDirectory() as tmp:
                    env = {**os.environ, "HOME": tmp, "LGMS_AUDIO_ROOT": tmp}
                    subprocess.run([sys.executable, *args], check=True, env=env)
            else:
                subprocess.run([sys.executable, *args], check=True)
    print(
        "Local checks finished. Review provider errors above. Reopen Desktop. No plugin ZIP was replaced."
    )


if __name__ == "__main__":
    os.chdir(Path(__file__).resolve().parent)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--check", action="store_true", help="Compare with origin without installing"
    )
    if parser.parse_args().check:
        check_update()
    else:
        update()
