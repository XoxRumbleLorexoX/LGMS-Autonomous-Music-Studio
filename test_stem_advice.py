"""Disposable tones only. Never count these as listening evidence."""

import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
from scipy.io import wavfile

import jobs
from bounce import digest
from stem_advice import confirm, diagnose
from stem_session import mix_stems


class Advice(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(
            patch.dict(os.environ, HOME=str(self.root), LGMS_AUDIO_ROOT=str(self.root))
        )
        self.sources = ["Bed.wav", "Voice.wav"]
        for name, hz, amp in zip(self.sources, [1250, 1350], [5500, 3000], strict=True):
            t = np.arange(64000) / 16000
            wavfile.write(
                self.root / name,
                16000,
                (amp * np.sin(2 * np.pi * hz * t)).astype(np.int16),
            )
        self.hashes = [digest(self.root / name) for name in self.sources]
        self.version = mix_stems(self.sources)

    def check_mix(self, edits):
        v = mix_stems(self.sources, edits=edits)
        return diagnose(Path(v["session"]), v["session_sha256"], 2, 1)

    def test_bounds(self):
        for edits in (
            [{"track": 1, "gain_db": -5}],
            [{"track": 1, "mute": True}],
            [{"track": 1, "balance": 1}, {"track": 2, "balance": -1}],
            [{"track": 1, "automation": [[0, 0], [1, 0], [1.1, -10]]}],
        ):
            self.assertEqual(self.check_mix(edits)["status"], "skipped")
        path = Path(self.version["session"])
        with self.assertRaises(ValueError):
            diagnose(path, "invalid", 2, 1)
        with self.assertRaises(ValueError):
            diagnose(path, self.version["session_sha256"], 2, 2)
        with self.assertRaisesRegex(ValueError, "No verified"):
            confirm(self.check_mix([]), self.version)

    @unittest.skipUnless(
        shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg required"
    )
    def test_queued_trial(self):
        parent = jobs.enqueue_production(self.version["session"])["job"]
        self.assertTrue(jobs.worker())
        advice = jobs.stem_balance_review(parent, 2, 1)
        self.assertEqual(advice["first_intervals_s"], [[0, 4]])
        self.assertEqual(advice["status"], "suggested")
        self.assertFalse(jobs.worker())
        child = jobs.stem_balance_review(parent, 2, 1, True)
        repeated = jobs.stem_balance_review(parent, 2, 1, True)
        self.assertTrue(repeated["existing"])
        self.assertEqual(repeated["job"], child["job"])
        trial = child["stem_revision"]["balance_review"]
        self.assertEqual(trial["trial_competing_windows"], 16)
        self.assertAlmostEqual(
            trial["median_gap_db"] - trial["trial_median_gap_db"], 2.11, delta=0.02
        )
        self.assertTrue(jobs.worker())
        result = jobs.review_result(child["job"])
        self.assertEqual(result["stem_revision"]["balance_review"], trial)
        self.assertIn("Presence-band trial", Path(result["report"]).read_text())
        self.assertEqual(
            jobs.stem_balance_review(child["job"], 2, 1, True)["edits"], []
        )
        self.assertEqual(
            self.hashes, [digest(self.root / name) for name in self.sources]
        )

    def sparse(self):
        rate, bed = wavfile.read(self.root / "Bed.wav")
        bed[:8000] //= 8
        bed[20000:40000] //= 8
        bed[48000:] //= 8
        wavfile.write(self.root / "Sparse.wav", rate, bed)
        return mix_stems(
            ["Sparse.wav", "Voice.wav"],
            edits=[{"track": 1, "automation": [[0, -0.2], [0.9, 0.5], [3.1, -0.3]]}],
        )

    def test_sections(self):
        v = self.sparse()
        args = Path(v["session"]), v["session_sha256"], 2, 1
        self.assertEqual(diagnose(*args)["status"], "skipped")
        review = diagnose(*args, section_automation=True)
        self.assertEqual(review["first_intervals_s"], [[0.5, 1.25], [2.5, 3]])
        with self.assertRaisesRegex(ValueError, "targeted section"):
            confirm(review, v)
        trial = mix_stems(session=v["session"], edits=review["edits"])
        verified = confirm(review, trial)
        self.assertEqual(len(verified["sections"]), 2)
        for part in verified["sections"]:
            self.assertGreater(part["before_db"] - part["after_db"], 1)
            self.assertLessEqual(part["cut_db"], 2.5)
        before = wavfile.read(v["mix"])[1]
        after = wavfile.read(trial["mix"])[1]
        np.testing.assert_array_equal(before[:8000], after[:8000])
        np.testing.assert_array_equal(before[20000:40000], after[20000:40000])
        np.testing.assert_array_equal(before[48000:], after[48000:])
        self.assertFalse(np.array_equal(before[8000:20000], after[8000:20000]))

    def test_no_overflow(self):
        from stem_advice import _section_curve

        for curve in ([[0.001 * i, 0] for i in range(512)], [[0, -89]]):
            points, reason = _section_curve(
                curve, [(1, 3)], np.array([5.0] * 4), 4000, 16000
            )
            self.assertFalse(points)
            self.assertIn("Combined automation", reason)

    @unittest.skipUnless(
        shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg required"
    )
    def test_section_worker(self):
        v = self.sparse()
        job = jobs.enqueue_production(v["session"])["job"]
        self.assertTrue(jobs.worker())
        result = jobs.stem_balance_review(
            job, 2, 1, enqueue=True, section_automation=True
        )
        self.assertTrue(jobs.worker())
        checked = jobs.review_result(result["job"])
        self.assertEqual(checked["stem_revision"], result["stem_revision"])
        report = Path(checked["report"]).read_text()
        self.assertIn("Backing automation", report)
        self.assertIn("0.500–1.250 s", report)
        self.assertIn("2.500–3.000 s", report)
        self.assertEqual(digest(Path(v["session"])), v["session_sha256"])

    def test_rank_ties_and_inactive(self):
        from stem_advice import strongest_overlap

        shutil.copyfile(self.root / "Bed.wav", self.root / "Other.wav")
        shutil.copyfile(self.root / "Bed.wav", self.root / "Quiet.wav")
        v = mix_stems(
            [*self.sources, "Other.wav", "Quiet.wav"],
            edits=[{"track": 4, "gain_db": -18}],
        )
        order = [2, 4, 3, 1]
        ranked = strongest_overlap(
            Path(v["session"]), v["session_sha256"], order, lambda: None
        )
        self.assertEqual(ranked["tracks"], [2, 3])
        self.assertEqual([item["backing"] for item in ranked["ranking"]], [3, 1, 4])
        self.assertEqual(ranked["ranking"][2]["db_seconds"], 0)
        self.assertEqual(order, [2, 4, 3, 1])
