"""Fast-forward the local studio in place. Keep Desktop configuration unchanged."""

import argparse
import fcntl
import os
import re
import shutil
import subprocess
import sys
import tempfile
import uuid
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


def validate_candidate(latest, tmp):
    """Exercise the exact commit and dependency wheels before touching installed files."""
    root = Path(tmp).resolve()
    checkout = root / "candidate"
    wheels = root / "wheels"
    home = root / "home"
    home.mkdir()
    wheels.mkdir()
    subprocess.run(["git", "init", "-q", str(checkout)], check=True)
    for args in (
        ["fetch", "--depth=1", str(Path.cwd()), latest],
        ["checkout", "--detach", latest],
    ):
        subprocess.run(["git", *args], cwd=checkout, check=True)
    python = root / "env" / "bin" / "python"
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith(("LGMS_", "PYTHON", "GIT_", "PIP_"))
    }
    env.update(
        HOME=str(home),
        LGMS_AUDIO_ROOT=str(home),
        PIP_CONFIG_FILE=os.devnull,
        PIP_DISABLE_PIP_VERSION_CHECK="1",
        PATH=str(python.parent) + os.pathsep + os.environ["PATH"],
    )
    env.pop("VIRTUAL_ENV", None)
    for args in (
        [sys.executable, "-m", "venv", str(root / "env")],
        [python, "fetch_upstreams.py"],
        [
            python,
            "-m",
            "pip",
            "download",
            "--only-binary=:all:",
            "-d",
            str(wheels),
            "-r",
            "requirements.txt",
        ],
        [
            python,
            "-m",
            "pip",
            "install",
            "--no-index",
            "--find-links",
            str(wheels),
            "-r",
            "requirements.txt",
        ],
        [python, "-m", "pip", "check"],
        [python, "-m", "unittest", "discover"],
        [python, "desktop.py", "--diagnose"],
    ):
        subprocess.run(args, check=True, cwd=checkout, env=env)
    return wheels


def ensure_unchanged(before):
    if (
        git("rev-parse", "HEAD") != before
        or git("status", "--porcelain")
        or git("branch", "--show-current") != BRANCH
    ):
        raise SystemExit("Checkout changed during update. No merge attempted.")


ENV = Path(".venv")


def recovery_dir():
    return Path(git("rev-parse", "--absolute-git-dir")) / "lgms-recovery"


def checkpoint(before, latest):
    folder = recovery_dir()
    if (
        not ENV.is_dir()
        or ENV.is_symlink()
        or ENV.stat().st_dev != folder.parent.stat().st_dev
        or Path(sys.prefix).resolve() != ENV.resolve()
    ):
        raise SystemExit("Use the installed local .venv on the same volume as Git.")
    folder.mkdir(mode=0o700)
    try:
        shutil.copytree(ENV, folder / "original", symlinks=True)
        with (folder / "commits").open("x") as out:
            out.write(f"{before} {latest}\n")
            out.flush()
            os.fsync(out.fileno())
    except BaseException:
        shutil.rmtree(folder)
        raise
    return folder


def restore(folder):
    before, latest = (folder / "commits").read_text().split()
    if not all(re.fullmatch("[0-9a-f]{40}", sha) for sha in (before, latest)):
        raise SystemExit("Invalid recovery record.")
    current = git("rev-parse", "HEAD")
    if current not in (before, latest):
        raise SystemExit(
            "Unexpected checkout revision. Preserve recovery files for manual review."
        )
    ensure_unchanged(current)
    original = folder / "original"
    failed = folder / "failed"
    if (
        original.is_symlink()
        or not original.is_dir()
        or ENV.is_symlink()
        or failed.is_symlink()
    ):
        raise SystemExit("Unexpected recovery layout. Review locally.")
    if failed.exists() == ENV.exists():
        raise SystemExit("Ambiguous environment. Review locally.")
    if current != before:
        # Two-tree checkout protects untracked files, including ignored collisions.
        git("read-tree", "-m", "-u", latest, before)
        git(
            "update-ref",
            "-m",
            "LGMS failed update recovery",
            "refs/heads/" + BRANCH,
            before,
            latest,
        )
        ensure_unchanged(before)
    if ENV.exists():
        ENV.rename(failed)
    original.rename(ENV)
    archive = folder.with_name("lgms-failed-" + uuid.uuid4().hex)
    folder.rename(archive)
    print("Restored previous source and Python environment", before, flush=True)
    print("Failed environment retained for inspection in", archive, flush=True)


def recover():
    with idle_studio():
        folder = recovery_dir()
        if folder.is_symlink() or not folder.is_dir():
            raise SystemExit("No local update checkpoint.")
        restore(folder)


def update():
    if recovery_dir().exists():
        raise SystemExit(
            "Pending update checkpoint. Inspect it and use --recover before retrying."
        )
    if git("branch", "--show-current") != BRANCH:
        raise SystemExit("Expected branch " + BRANCH)
    if git("status", "--porcelain"):
        raise SystemExit("Preserve local changes before updating. No files changed.")
    before = git("rev-parse", "HEAD")
    with idle_studio(), tempfile.TemporaryDirectory() as stage:
        print("Previous revision", before, flush=True)
        subprocess.run(["git", "fetch", "origin", "refs/heads/" + BRANCH], check=True)
        latest = git("rev-parse", "FETCH_HEAD")
        ensure_unchanged(before)
        if subprocess.run(
            ["git", "merge-base", "--is-ancestor", before, latest], check=False
        ).returncode:
            raise SystemExit("Local history diverges. No reset or merge attempted.")
        changes = git("diff", "--name-only", before, latest).splitlines()
        print("Testing candidate before installation", latest, flush=True)
        wheels = validate_candidate(latest, stage)
        ensure_unchanged(before)
        folder = checkpoint(before, latest)
        try:
            ensure_unchanged(before)
            if before != latest:
                subprocess.run(
                    ["git", "merge", "--ff-only", "--no-overwrite-ignore", latest],
                    check=True,
                )
            ensure_unchanged(latest)
            if any(p.startswith("vendor/") for p in changes):
                print(
                    "Bundled providers changed. Review SETUP.md before rebuilding compiled providers.",
                    flush=True,
                )
            for args in (
                ["fetch_upstreams.py"],
                [
                    "-m",
                    "pip",
                    "install",
                    "--no-index",
                    "--find-links",
                    str(wheels),
                    "-r",
                    "requirements.txt",
                ],
                ["-m", "pip", "check"],
                ["desktop.py", "--diagnose"],
            ):
                subprocess.run([sys.executable, *args], check=True)
            ensure_unchanged(latest)
        except BaseException:
            print("Update failed. Attempting recovery from", folder, flush=True)
            restore(folder)
            raise
        shutil.rmtree(folder)
        print("Installed source revision", latest, flush=True)
    print(
        "Local checks finished. Review provider errors above. Reopen Desktop. No plugin ZIP was replaced."
    )


if __name__ == "__main__":
    os.chdir(Path(__file__).resolve().parent)
    parser = argparse.ArgumentParser(description=__doc__)
    options = parser.add_mutually_exclusive_group()
    options.add_argument(
        "--check", action="store_true", help="Compare with origin without installing"
    )
    options.add_argument(
        "--recover",
        action="store_true",
        help="Restore a pending local update checkpoint",
    )
    args = parser.parse_args()
    if args.recover:
        recover()
    elif args.check:
        check_update()
    else:
        update()
