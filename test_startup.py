import os
import plistlib
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

import numpy as np

import jobs
import startup


class LoginTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.audio = self.root / "Music & Sounds"
        self.audio.mkdir()
        self.enterContext(
            patch.dict(os.environ, HOME=str(self.root), LGMS_AUDIO_ROOT=str(self.audio))
        )
        self.enterContext(
            patch(
                "startup.shutil.which", side_effect=lambda name: "/test tools/" + name
            )
        )

    def test_preview_and_reversible_install(self):
        path = startup.destination()
        expected = startup.plan()
        self.assertFalse(path.exists())
        self.assertEqual(
            set(expected["EnvironmentVariables"]), {"PATH", "LGMS_AUDIO_ROOT"}
        )
        self.assertFalse(expected["KeepAlive"])
        self.assertTrue(expected["RunAtLoad"])
        startup.enable()
        if sys.platform == "darwin":
            subprocess.run(["/usr/bin/plutil", "-lint", str(path)], check=True)
        saved = path.read_bytes()
        self.assertEqual(plistlib.loads(saved), expected)
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(startup.enable(), "already configured")
        startup.disable()
        self.assertFalse(path.exists())
        self.assertEqual(next(self.root.rglob("*.plist")).read_bytes(), saved)
        with self.assertRaises(ValueError):
            startup.login()

    def test_owner_stop_and_lock(self):
        startup.enable()
        with patch("jobs.worker") as worker:
            with patch("jobs.worker_locked", return_value=True):
                self.assertEqual(startup.login(), "worker already running")
            jobs.stop_reviews()
            self.assertEqual(startup.login(), "emergency stop remains active")
            worker.assert_not_called()
            self.assertTrue(jobs.review_status()["emergency_stop"])
            with jobs.database() as db:
                db.execute("DELETE FROM settings WHERE key='stop'")
            startup.login()
            worker.assert_called_once_with(watch=True)

    def test_root_change(self):
        startup.enable()
        with patch.dict(os.environ, LGMS_AUDIO_ROOT=str(self.root)):
            with self.assertRaises(ValueError):
                startup.enable()
            with self.assertRaises(ValueError):
                startup.login()

    def test_conflict_and_symlink(self):
        path = startup.destination()
        path.parent.mkdir(parents=True)
        path.write_bytes(plistlib.dumps({"Label": "another job"}))
        path.chmod(0o600)
        for method in (startup.enable, startup.disable):
            with self.assertRaises(ValueError):
                method()
        original = path.rename(self.root / "original")
        path.symlink_to(original)
        with self.assertRaises(ValueError):
            startup.enable()
        self.assertTrue(path.is_symlink())

    def test_dependency_missing(self):
        with (
            patch("startup.shutil.which", return_value=None),
            self.assertRaises(ValueError),
        ):
            startup.enable()
        self.assertFalse(startup.destination().exists())


@unittest.skipUnless(
    shutil.which("ffmpeg") and shutil.which("ffprobe"), "requires FFmpeg"
)
class LoginWorker(unittest.TestCase):
    def test_worker_lifecycle(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            with patch.dict(os.environ, HOME=str(root), LGMS_AUDIO_ROOT=str(root)):
                startup.enable()
                config = startup.read_config()
                env = {**os.environ, **config["EnvironmentVariables"]}
                with wave.open(str(root / "input.wav"), "wb") as out:
                    out.setparams((1, 2, 24000, 0, "NONE", "PCM"))
                    data = np.sin(2 * np.pi * 440 * np.arange(96000) / 24000)
                    out.writeframes((data * 4000).astype("<i2").tobytes())
                job = jobs.enqueue_review("input.wav")["job"]
                # Exercise the login handler without calling the OS login manager.
                command = [
                    sys.executable,
                    "-c",
                    "import startup; print(startup.login())",
                ]
                with subprocess.Popen(
                    command, env=env, cwd=startup.SCRIPT.parent
                ) as proc:
                    try:
                        for _ in range(600):
                            status = jobs.review_status(job)
                            if (
                                status["state"] in ("complete", "failed")
                                or proc.poll() is not None
                            ):
                                break
                            time.sleep(0.1)
                        self.assertEqual(status["state"], "complete", status)
                        self.assertTrue(jobs.worker_locked())
                    finally:
                        jobs.stop_reviews()
                        try:
                            proc.wait(timeout=12)
                        except subprocess.TimeoutExpired:
                            proc.terminate()
                            raise
                    self.assertEqual(proc.returncode, 0)
                self.assertFalse(jobs.worker_locked())
                stopped = subprocess.run(
                    command,
                    capture_output=True,
                    env=env,
                    cwd=startup.SCRIPT.parent,
                    check=True,
                    timeout=12,
                )
                self.assertIn(b"emergency stop remains active", stopped.stdout)
