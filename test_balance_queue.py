"""Synthetic production and worker recovery on disposable files."""

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
from scipy.io import wavfile

import jobs
from stem_session import mix_stems


@unittest.skipUnless(
    shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg required"
)
class Automatic(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(
            patch.dict(os.environ, HOME=str(self.root), LGMS_AUDIO_ROOT=str(self.root))
        )
        t = np.arange(64000) / 16000
        for name, hz, amp in [("bed", 1250, 5500), ("lead", 1350, 3000)]:
            wavfile.write(
                self.root / (name + ".wav"),
                16000,
                (amp * np.sin(t * 2 * np.pi * hz)).astype(np.int16),
            )
        self.v = mix_stems(["bed.wav", "lead.wav"])

    def enqueue(self, pair=None):
        return jobs.enqueue_production(self.v["session"], auto_balance=pair or [2, 1])[
            "job"
        ]

    def task(self, job):
        return jobs.review_status(job)["auto_balance"]

    def test_through_worker(self):
        job = self.enqueue()
        self.assertEqual(self.enqueue(), job)
        self.assertTrue(jobs.worker())
        self.assertEqual(self.task(job)["state"], "pending")
        jobs.control_review(job, "pause")
        self.assertFalse(jobs.worker())
        jobs.control_review(job, "resume")
        jobs.save_preference("style", "changed after submission")
        self.assertEqual(jobs.queue_health()["balance_pending"], 1)
        subprocess.run(
            [sys.executable, jobs.__file__, "--once"], check=True, timeout=120
        )
        self.assertEqual(jobs.queue_health()["balance_pending"], 0)
        child = self.task(job)["child"]
        self.assertEqual(self.task(job)["child_state"], "queued")
        self.assertTrue(jobs.worker())
        self.assertFalse(jobs.worker())
        result = jobs.review_result(child)
        self.assertEqual(self.task(job)["child_state"], "complete")
        self.assertTrue(result["stem_revision"]["automatic"])
        self.assertEqual(result["stem_revision"]["parent_job"], job)
        self.assertIn("revision_check", result)
        self.assertFalse(result["release_approved"])
        with jobs.database() as db:
            row = jobs.get(db, child)
        self.assertNotIn("style", jobs.production_spec(row)["preferences"])

    def test_no_intervention(self):
        job = self.enqueue([1, 2])
        self.assertTrue(jobs.worker())
        self.assertTrue(jobs.worker())
        self.assertEqual(self.task(job)["state"], "skipped")
        self.assertFalse(jobs.worker())
        self.assertEqual(self.enqueue([1, 2]), job)

    def test_safety(self):
        for pair in ([1, 1], [1, 3], [1], [True, 2]):
            with self.assertRaises(ValueError):
                self.enqueue(pair)
        with self.assertRaises(ValueError):
            jobs.enqueue_production("bed.wav", auto_balance=[1, 2])
        job = self.enqueue()
        with jobs.database() as db:
            jobs.mark(db, job, "complete", "fixture")
        jobs.stop_reviews()
        self.assertEqual(self.task(job)["state"], "paused")
        with self.assertRaises(ValueError):
            jobs.control_review(job, "resume")
        jobs.control_review(job, "cancel")
        with jobs.database() as db:
            db.execute("UPDATE settings SET value=0 WHERE key='stop'")
        with self.assertRaisesRegex(ValueError, "no longer pending"):
            jobs._enqueue(self.root / "bed.wav", "fake", -16, parent=job)
        self.assertEqual(len(jobs.review_status()["jobs"]), 1)
        self.assertFalse(jobs.worker())

    def test_cancel_baseline(self):
        job = self.enqueue()
        jobs.control_review(job, "cancel")
        self.assertEqual(self.task(job)["state"], "cancelled")
        self.assertEqual(jobs.queue_health()["balance_pending"], 0)
        self.assertFalse(jobs.worker())

    def test_bounded_restart(self):
        job = self.enqueue()
        with jobs.database() as db:
            jobs.mark(db, job, "complete", "fixture")
        with patch("jobs._stem_revision", side_effect=SystemExit):
            for _ in range(2):
                with self.assertRaises(SystemExit):
                    jobs.worker()
        self.assertTrue(jobs.worker())
        self.assertEqual(self.task(job)["state"], "failed")
        self.assertFalse(jobs.worker())

    def test_priority_chain(self):
        t = np.arange(64000) / 16000
        wavfile.write(
            self.root / "louder.wav",
            16000,
            (7600 * np.sin(2 * np.pi * 1410 * t)).astype(np.int16),
        )
        v = mix_stems(["bed.wav", "lead.wav", "louder.wav"])
        with self.assertRaises(ValueError):
            jobs.enqueue_production(v["session"], auto_balance=[2, 1, 1])
        root = jobs.enqueue_production(v["session"], auto_balance=[2, 1, 3])["job"]
        for _ in range(5):
            self.assertTrue(jobs.worker(), self.task(root))
        self.assertFalse(jobs.worker())
        chain = self.task(root)["chain"]
        self.assertEqual(len(chain), 3)
        self.assertEqual(chain[0], root)
        self.assertEqual(self.task(root)["latest_job"], chain[-1])
        first = jobs.review_result(chain[1])
        second = jobs.review_result(chain[2])
        ranking = first["stem_revision"]["balance_review"]["ranking"]
        self.assertEqual([r["backing"] for r in ranking], [3, 1])
        self.assertIn("Backing priority", Path(first["report"]).read_text())
        self.assertEqual(second["stem_revision"]["balance_review"]["tracks"], [2, 1])
        self.assertEqual(
            second["stem_revision"]["base_job"],
            root if first["revision_check"]["keep_parent"] else chain[1],
        )
        self.assertEqual(
            second["stem_revision"]["parent_sha256"], first["playback"]["source_sha256"]
        )
        self.assertNotIn("auto_balance", second)
        self.assertEqual(second["stem_revision"]["chain_job"], root)
        self.assertEqual(
            second["stem_revision"]["chain_sha256"],
            jobs.review_result(root)["playback"]["source_sha256"],
        )
        self.assertFalse(
            first["revision_check"]["keep_parent"], first["revision_check"]["reasons"]
        )
        from delivery_inventory import verify_delivery
        from listening import stem_revision_comparison

        cumulative = second["revision_check"]["chain_comparison"]
        folder = Path(second["report"]).parent
        self.assertEqual(
            cumulative["retained_sha256"], second["playback"]["source_sha256"]
        )
        self.assertIn("Revision/ChainB.wav", Path(second["report"]).read_text())
        trial = stem_revision_comparison(chain[-1], whole_chain=True)
        self.assertTrue(Path(trial["player"]).is_file())
        moved = self.root / "Archive"
        shutil.copytree(folder, moved)
        verify_delivery(str(moved), second["delivery"]["manifest_sha256"])
        (moved / "Revision/Baseline.wav").write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "checksum mismatch"):
            verify_delivery(str(moved))

        self.assertFalse(second["release_approved"])

    def test_two_holds_finish(self):
        job = self.enqueue()
        with jobs.database() as db:
            jobs.mark(db, job, "complete", "fixture")
        with patch(
            "jobs.review_result",
            return_value={
                "delivery": {"stem_session": "dummy"},
                "stem_revision": {"prior_holds": 1},
                "revision_check": {"keep_parent": True},
            },
        ):
            self.assertTrue(jobs.worker())
        self.assertEqual(self.task(job)["state"], "skipped")
        self.assertIn("Two consecutive", self.task(job)["reason"])
        self.assertFalse(jobs.worker())

    def test_cancel_during_ranking(self):
        from stem_advice import strongest_overlap

        job = self.enqueue()
        self.assertTrue(jobs.worker())

        def cancel(*args):
            result = strongest_overlap(*args)
            jobs.control_review(job, "cancel")
            return result

        before = set(self.root.glob("LGMS-Mix-*"))
        with patch("stem_advice.strongest_overlap", side_effect=cancel):
            self.assertTrue(jobs.worker())
        self.assertEqual(self.task(job)["state"], "cancelled")
        self.assertEqual(self.task(job)["chain"], [job])
        self.assertEqual(before, set(self.root.glob("LGMS-Mix-*")))
        self.assertFalse(jobs.worker())
