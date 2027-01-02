"""Disposable local choices. No live votes or acceptance registrations."""

import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
from scipy.io import wavfile

import jobs
import listening
from balance_learning import _summarise, balance_preferences, policy
from stem_session import mix_stems


class Personal(unittest.TestCase):
    def test_thresholds(self):
        rows = [(str(i), [str(i)], "previous") for i in range(3)]
        self.assertEqual(_summarise("", rows[:2])["maximum_cut_db"], 2.5)
        records = rows + [("duplicate", ["1", "3"], "revision"), ("tie", ["4"], "tie")]
        self.assertEqual(_summarise("", records)["maximum_cut_db"], 1.25)
        self.assertIsNone(
            _summarise("", records + [("n", ["5"], "neither")])["preference"]
        )
        self.assertEqual(
            len(
                _summarise("", [(str(i), [i], "revision") for i in range(16)])[
                    "trial_ids"
                ]
            ),
            12,
        )

    @unittest.skipUnless(
        shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg required"
    )
    def test_local_replay(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(
            patch.dict(os.environ, HOME=str(root), LGMS_AUDIO_ROOT=str(root))
        )
        t = np.arange(64000) / 16000
        for name, hz, amp in [("bed", 1210, 5500), ("lead", 1310, 3000)]:
            wavfile.write(
                root / (name + ".wav"),
                16000,
                (amp * np.sin(t * 2 * np.pi * hz)).astype(np.int16),
            )
        session = mix_stems(["bed.wav", "lead.wav"])["session"]
        jobs.save_preference("style", "Soul")
        with self.assertRaisesRegex(ValueError, "auto_balance"):
            jobs.enqueue_production(session, learn_balance=True)
        parent = jobs.enqueue_production(session, auto_balance=[2, 1])["job"]
        for _ in range(3):
            self.assertTrue(jobs.worker())
        child = jobs.review_status(parent)["auto_balance"]["child"]
        with patch("listening.secrets.randbelow", return_value=1):
            trial = listening.stem_revision_comparison(child)
        self.assertEqual(balance_preferences()["trial_ids"], [])
        listening.blind_choice(trial["trial"], "B", "synthetic")
        result = balance_preferences(" SOUL ")
        self.assertEqual(result["counts"]["previous"], 1, result)
        self.assertEqual(balance_preferences("other")["trial_ids"], [])
        self.assertEqual(
            policy("soul", [jobs.digest(root / "lead.wav")])["trial_ids"], []
        )
        Path(trial["player"]).with_name("B.wav").write_bytes(b"changed")
        self.assertEqual(balance_preferences()["unverified"], 1)
        synthetic = _summarise("soul", [(str(i), [i], "previous") for i in range(3)])
        with patch("balance_learning.policy", return_value=synthetic):
            job = jobs.enqueue_production(
                session, auto_balance=[2, 1], learn_balance=True
            )["job"]
        self.assertNotEqual(job, parent)
        for _ in range(3):
            self.assertTrue(jobs.worker())
        final = jobs.review_result(jobs.review_status(job)["auto_balance"]["child"])
        review = final["stem_revision"]["balance_review"]
        self.assertEqual(review["sections"][0]["cut_db"], 1.25)
        self.assertIn("1.25 dB", Path(final["report"]).read_text())
        self.assertFalse(final["release_approved"])
