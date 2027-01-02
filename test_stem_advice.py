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
