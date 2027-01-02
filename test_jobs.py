import os
import shutil
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

import numpy as np
from scipy.io import wavfile

import jobs


@unittest.skipUnless(
    shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg required"
)
class Queue(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        env = patch.dict(
            os.environ, LGMS_AUDIO_ROOT=str(self.root), HOME=str(self.root)
        )
        env.start()
        self.addCleanup(env.stop)
        self.src = self.root / "test.wav"
        tone = (3500 * np.sin(2 * np.pi * 440 * np.arange(44100 * 5) / 44100)).astype(
            "int16"
        )
        wavfile.write(self.src, 44100, tone)
        self.job = jobs.enqueue_review("test.wav")["job"]

    def status(self):
        return jobs.review_status(self.job)

    def test_complete_and_recover(self):
        original = jobs.digest(self.src)
        self.assertTrue(jobs.worker())
        result = self.status()
        self.assertEqual(result["state"], "complete", result)
        self.assertEqual(jobs.digest(self.src), original)
        self.assertEqual(result["attempts"], 1)
        selected = jobs.review_result(self.job)
        path = Path(result["folder"]) / "Review.json"
        raw = path.read_bytes()
        self.assertEqual(selected["recorded_manifest_sha256"], jobs.digest(path))
        self.assertEqual(result["recorded_manifest_sha256"], jobs.digest(path))
        path.write_bytes(raw + b" ")
        with self.assertRaisesRegex(ValueError, "worker record"):
            jobs.review_result(self.job)
        path.write_bytes(raw)
        with jobs.database() as db:
            db.execute("UPDATE output_hashes SET sha=NULL WHERE job=?", (self.job,))
        with self.assertRaisesRegex(ValueError, "Missing recorded manifest"):
            jobs.review_result(self.job)
        with jobs.database() as db:
            db.execute(
                "UPDATE output_hashes SET sha=? WHERE job=?",
                (jobs.digest(path), self.job),
            )
        self.assertEqual(selected["selected_file"], "Candidate.wav")
        self.assertEqual(selected["trials"][0]["method"], "gain")
        vote = jobs.review_decision(self.job, "prefer_A", "Keep dynamics")
        self.assertFalse(vote["release_approved"])
        self.assertEqual(self.status()["history"][-1]["detail"], "Keep dynamics")
        with jobs.database() as db:
            jobs.mark(db, self.job, "running", "manifest")
        self.assertFalse(jobs.worker())
        self.assertEqual(self.status()["state"], "complete")
        (Path(result["folder"]) / "A.wav").write_bytes(b"bad")
        with jobs.database() as db:
            jobs.mark(db, self.job, "running", "manifest")
        self.assertFalse(jobs.worker())
        self.assertEqual(self.status()["state"], "interrupted")
        self.assertEqual(self.status()["attempts"], 1)

    def test_existing_queue_upgrade(self):
        self.assertTrue(jobs.worker())
        path = Path(self.status()["folder"]) / "Review.json"
        before = jobs.digest(path)
        # Simulate a local queue created before the output hash table existed.
        with jobs.database() as db:
            db.execute("DROP TABLE output_hashes")
        self.assertIsNone(self.status()["recorded_manifest_sha256"])
        self.assertIsNone(jobs.review_result(self.job)["recorded_manifest_sha256"])
        self.assertEqual(jobs.digest(path), before)
        new = jobs.enqueue_review("test.wav", -18)["job"]
        with jobs.database() as db:
            self.assertIsNotNone(
                db.execute(
                    "SELECT job FROM output_hashes WHERE job=?", (new,)
                ).fetchone()
            )

    def test_controls(self):
        self.assertTrue(jobs.enqueue_review(str(self.src))["existing"])
        jobs.control_review(self.job, "pause")
        self.assertFalse(jobs.worker())
        jobs.control_review(self.job, "resume")
        jobs.stop_reviews()
        with self.assertRaises(ValueError):
            jobs.control_review(self.job, "resume")
        self.assertFalse(jobs.worker())
        jobs.control_review(self.job, "cancel")
        self.assertEqual(self.status()["state"], "cancelled")

    def test_input_changed(self):
        self.src.write_bytes(b"changed")
        self.assertTrue(jobs.worker())
        self.assertEqual(self.status()["state"], "failed")
        self.assertFalse(list(self.root.glob("LGMS-Review-*")))

    def test_live_stop(self):
        with ThreadPoolExecutor(1) as pool:
            work = pool.submit(jobs.worker)
            for _ in range(100):
                if self.status()["state"] == "running":
                    break
                time.sleep(0.05)
            jobs.control_review(self.job, "pause")
            try:
                for _ in range(300):
                    if self.status()["state"] == "paused":
                        break
                    time.sleep(0.05)
                self.assertEqual(self.status()["state"], "paused")
                with self.assertRaises(BlockingIOError):
                    jobs.worker()
                jobs.control_review(self.job, "resume")
            finally:
                jobs.stop_reviews()
            self.assertTrue(work.result(timeout=15))
        self.assertEqual(self.status()["state"], "cancelled")

    def test_preferences(self):
        jobs.save_preference("instruments", "strings")
        jobs.save_preference("target_lufs", "-18")
        self.assertEqual(jobs.studio_preferences()["instruments"], "strings")
        job = jobs.enqueue_review("test.wav")["job"]
        self.assertEqual(jobs.review_status(job)["target"], -18)
        self.assertEqual(self.status()["target"], -16)
        jobs.save_preference("target_lufs", "")
        self.assertNotIn("target_lufs", jobs.studio_preferences())
        with self.assertRaises(ValueError):
            jobs.save_preference("permissions", "all")
        with self.assertRaises(ValueError):
            jobs.review_decision(job, "prefer_B", "not ready")
