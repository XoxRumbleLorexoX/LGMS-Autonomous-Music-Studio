import fcntl
import os
import subprocess
import tempfile
import unittest
from contextlib import chdir
from pathlib import Path
from unittest.mock import patch

import jobs
import update_studio as updater


class Updater(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        root = Path(tmp).resolve()
        self.enterContext(
            patch.dict(
                os.environ,
                HOME=tmp,
                LGMS_AUDIO_ROOT=tmp,
                GIT_AUTHOR_NAME="Test",
                GIT_AUTHOR_EMAIL="test@example.invalid",
                GIT_COMMITTER_NAME="Test",
                GIT_COMMITTER_EMAIL="test@example.invalid",
            )
        )
        src = root / "origin"
        self.src = src
        self.repo = root / "studio"

        def run(*args, cwd=root):
            subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)

        run("init", "-b", updater.BRANCH, str(src))
        (src / ".gitignore").write_text("*.zip\nproviders.local.json\n")
        (src / "studio.py").write_text("original")
        run("add", ".", cwd=src)
        run("commit", "-m", "first", cwd=src)
        run("clone", str(src), str(self.repo))
        (src / "studio.py").write_text("updated")
        run("commit", "-am", "second", cwd=src)
        self.enterContext(chdir(self.repo))
        self.run_git = run

    def test_revision(self):
        import studio

        with patch.object(studio, "ROOT", self.repo):
            before = studio.checkout_revision()
            self.assertEqual(before, updater.git("rev-parse", "HEAD"))
            self.run_git("pull", "--ff-only", cwd=self.repo)
            self.assertNotEqual(before, studio.checkout_revision())
        with patch.object(studio, "ROOT", self.repo.parent):
            self.assertIsNone(studio.checkout_revision())

    def test_update(self):
        files = ["lgms-studio.zip", "lgms-studio-mac.zip", "providers.local.json"]
        for name in files:
            Path(name).write_bytes(b"preserved")
        commands = []
        real_run = subprocess.run

        def fake(args, **kwargs):
            if args[0] == "git":
                return real_run(args, **kwargs)
            commands.append(args[1:])
            if "unittest" in args:
                self.assertNotEqual(kwargs["env"]["HOME"], os.environ["HOME"])

        with patch.object(subprocess, "run", side_effect=fake):
            updater.update()
        self.assertEqual(Path("studio.py").read_text(), "updated")
        for name in files:
            self.assertEqual(Path(name).read_bytes(), b"preserved")
        self.assertEqual(commands[-1], ["desktop.py", "--diagnose"])
        self.assertIn(["-m", "unittest", "discover"], commands)

    def test_check_only(self):
        from contextlib import redirect_stdout
        from io import StringIO

        before = updater.git("rev-parse", "HEAD")
        Path("studio.py").write_text("my edits")
        with (
            redirect_stdout(StringIO()) as out,
            patch.object(updater, "idle_studio", side_effect=AssertionError),
        ):
            updater.check_update()
        self.assertIn("Different commits", out.getvalue())
        self.assertIn("Local changes", out.getvalue())
        self.assertEqual(updater.git("rev-parse", "HEAD"), before)
        self.assertEqual(Path("studio.py").read_text(), "my edits")
        self.assertFalse(Path(".git/FETCH_HEAD").exists())
        Path("studio.py").write_text("original")
        self.run_git("pull", "--ff-only", cwd=self.repo)
        with redirect_stdout(StringIO()) as out:
            updater.check_update()
        self.assertIn("Same commit", out.getvalue())

    def test_protect_ignored_config(self):
        name = "providers.local.json"
        (self.src / name).write_text("upstream fixture")
        self.run_git("add", "-f", name, cwd=self.src)
        self.run_git("commit", "-m", "collision", cwd=self.src)
        Path(name).write_text("local fixture")
        with self.assertRaises(subprocess.CalledProcessError):
            updater.update()
        self.assertEqual(Path(name).read_text(), "local fixture")
        self.assertEqual(Path("studio.py").read_text(), "original")

    def test_guards(self):
        with (jobs.state_dir() / "worker.lock").open("a") as stream:
            fcntl.flock(stream, fcntl.LOCK_EX)
            with self.assertRaisesRegex(SystemExit, "Worker active"):
                updater.update()
        Path("studio.py").write_text("local work")
        with self.assertRaisesRegex(SystemExit, "local changes"):
            updater.update()
        self.assertEqual(Path("studio.py").read_text(), "local work")
        self.run_git("commit", "-am", "local change", cwd=self.repo)
        with self.assertRaisesRegex(SystemExit, "diverges"):
            updater.update()
        self.run_git("checkout", "-b", "other", cwd=self.repo)
        with self.assertRaisesRegex(SystemExit, "Expected branch"):
            updater.update()
