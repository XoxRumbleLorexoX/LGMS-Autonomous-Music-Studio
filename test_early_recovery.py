"""Disposable worker crashes before the first delivery folder exists."""

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

import numpy as np
from scipy.io import wavfile

import jobs

CRASH_BEFORE_OUTPUT = """
import os, sys, jobs
if sys.argv[1] == "preflight":
    jobs.check_source = lambda row: os._exit(78)
    jobs.worker()
else:
    import production
    production._geometry = lambda path: os._exit(79)
    jobs.child(sys.argv[1], os.getppid())
"""


@unittest.skipUnless(
    shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg required"
)
class EarlyRecovery(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(
            patch.dict(os.environ, HOME=str(self.root), LGMS_AUDIO_ROOT=str(self.root))
        )
        self.src = self.root / "Tone.wav"
        wavfile.write(
            self.src, 24000, (np.sin(np.arange(72000) * 0.12) * 3200).astype("int16")
        )
        self.sha = jobs.digest(self.src)

    def interrupt(self, production=False):
        job = (jobs.enqueue_production if production else jobs.enqueue_review)(
            self.src.name
        )["job"]
        if production:
            with jobs.database() as db:
                db.execute("UPDATE jobs SET attempts=1 WHERE id=?", (job,))
                jobs.mark(db, job, "running", "preflight")
        crash = subprocess.run(
            [
                sys.executable,
                "-c",
                CRASH_BEFORE_OUTPUT,
                job if production else "preflight",
            ],
            start_new_session=True,
            cwd=Path(jobs.__file__).parent,
            timeout=60,
            check=False,
        )
        self.assertEqual(crash.returncode, 79 if production else 78)
        info = jobs.review_status(job)
        self.assertEqual(info["stage"], "analysis" if production else "preflight")
        self.assertFalse(Path(info["folder"]).exists())
        return job

    def test_preflight_restart(self):
        job = self.interrupt()
        self.assertTrue(jobs.worker())
        result = jobs.review_status(job)
        self.assertEqual(result["state"], "complete", result)
        self.assertEqual(result["attempts"], 2)
        self.assertTrue(result["folder"].endswith("-recovered"))
        self.assertEqual(jobs.digest(self.src), self.sha)
        self.assertEqual(sum(h["stage"] == "master" for h in result["history"]), 1)
        self.assertFalse(jobs.worker())

    def test_production_pause_restart(self):
        job = self.interrupt(True)
        jobs.control_review(job, "pause")
        self.assertFalse(jobs.worker())
        self.assertEqual(jobs.review_status(job)["state"], "paused")
        self.assertFalse(jobs.worker())
        jobs.control_review(job, "resume")
        self.assertTrue(jobs.worker())
        result = jobs.review_status(job)
        self.assertEqual(result["state"], "complete", result)
        self.assertEqual(result["attempts"], 2)
        self.assertEqual(jobs.review_result(job)["input_backups"]["source"], self.sha)
        self.assertEqual(jobs.digest(self.src), self.sha)
        self.assertEqual(sum(h["stage"] == "master" for h in result["history"]), 1)

    def test_no_overwrite_after_pause(self):
        job = self.interrupt()
        jobs.control_review(job, "pause")
        self.assertFalse(jobs.worker())
        path = Path(jobs.review_status(job)["folder"])
        path.mkdir()
        (path / "Keep").write_text("private")
        jobs.control_review(job, "resume")
        self.assertTrue(jobs.worker())
        self.assertEqual(jobs.review_status(job)["state"], "failed")
        self.assertEqual((path / "Keep").read_text(), "private")
        self.assertFalse(path.with_name(path.name + "-recovered").exists())

    def test_blockers(self):
        for case in (
            "stop",
            "cancel",
            "changed",
            "occupied",
            "linked",
            "second",
            "late",
            "checkpoint",
        ):
            with self.subTest(case=case):
                src = self.root / (case + ".wav")
                shutil.copyfile(self.src, src)
                job = jobs.enqueue_review(src.name)["job"]
                with jobs.database() as db:
                    db.execute(
                        "UPDATE jobs SET attempts=? WHERE id=?",
                        (2 if case == "second" else 1, job),
                    )
                    jobs.mark(
                        db, job, "running", "master" if case == "late" else "decode"
                    )
                    if case == "checkpoint":
                        db.execute(
                            "INSERT INTO delivery_checkpoints VALUES(?,?)", (job, "{}")
                        )
                folder = Path(jobs.review_status(job)["folder"])
                if case == "changed":
                    src.write_bytes(b"changed")
                elif case == "occupied":
                    folder.mkdir()
                elif case == "linked":
                    folder.with_name(folder.name + "-recovered").symlink_to(
                        self.root / "missing"
                    )
                elif case == "cancel":
                    jobs.control_review(job, "cancel")
                elif case == "stop":
                    jobs.stop_reviews()
                self.assertFalse(jobs.worker())
                self.assertEqual(
                    jobs.review_status(job)["state"],
                    "cancelled" if case in ("stop", "cancel") else "interrupted",
                )
                if case == "stop":
                    self.assertTrue(jobs.review_status()["emergency_stop"])
                    with jobs.database() as db:
                        db.execute("DELETE FROM settings WHERE key='stop'")

    def test_signalled_child_has_one_retry(self):
        job = jobs.enqueue_review(self.src.name)["job"]
        with patch("jobs.subprocess.Popen") as launch:
            child = launch.return_value
            child.returncode = -9
            child.poll.return_value = -9
            self.assertTrue(jobs.worker())
            self.assertEqual(jobs.review_status(job)["state"], "queued")
            self.assertTrue(jobs.worker())
            self.assertEqual(jobs.review_status(job)["state"], "failed")
            self.assertFalse(jobs.worker())
            self.assertEqual(launch.call_count, 2)
            self.assertEqual(jobs.review_status(job)["attempts"], 2)

    def test_normal_child_error_is_final(self):
        job = jobs.enqueue_review(self.src.name)["job"]
        with patch("jobs.subprocess.Popen") as launch:
            child = launch.return_value
            child.returncode = 1
            child.poll.return_value = 1
            self.assertTrue(jobs.worker())
            self.assertEqual(jobs.review_status(job)["state"], "failed")
            self.assertFalse(jobs.worker())
            launch.assert_called_once()

    def test_bad_media_does_not_abort_recovery(self):
        job = jobs.enqueue_review(self.src.name)["job"]
        with jobs.database() as db:
            jobs.mark(db, job, "running", "manifest")
        with patch("jobs.verify_output", side_effect=wave.Error("bad header")):
            self.assertFalse(jobs.worker())
        self.assertEqual(jobs.review_status(job)["state"], "interrupted")
