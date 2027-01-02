"""Synthetic regression checks on local 24-bit PCM."""

import os
import shutil
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

import numpy as np

from bounce import digest
from revision_guard import render_guard, verify_guard


def write(path, x):
    raw = np.rint(x * 8388607).astype("<i4").view(np.uint8).reshape(-1, 4)[:, :3]
    with wave.open(str(path), "wb") as f:
        f.setparams((2, 3, 16000, 0, "NONE", "PCM"))
        f.writeframes(raw.tobytes())


@unittest.skipUnless(
    shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg required"
)
class Guard(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.dict(os.environ, LGMS_AUDIO_ROOT=str(self.root)))
        self.parent = self.root / "First.wav"
        self.local = self.root / "Next.wav"
        self.t = np.arange(64000) / 16000
        self.x = np.column_stack([0.18 * np.sin(2 * np.pi * 220 * self.t)] * 2)
        write(self.parent, self.x)
        self.report = {
            "retained": str(self.local),
            "priorities": [],
            "technical_status": "pass",
            "preferences": {
                "vocal_revision": {
                    "parent_mix": str(self.parent),
                    "parent_sha256": digest(self.parent),
                }
            },
        }

    def run_guard(self, y):
        write(self.local, y)
        self.report["whole_mix"] = {
            "technical_status": "pass",
            "candidate_sha256": digest(self.local),
        }
        render_guard(self.root, self.report, lambda s: None)
        return self.report["revision_check"]

    def test_local_loss(self):
        y = self.x.copy()
        y[16000:32000] *= 0.1
        decision = self.run_guard(y)
        self.assertEqual(decision["status"], "review")
        self.assertTrue(decision["keep_parent"])
        self.assertEqual(decision["comparison"]["events"][0]["second"], 1)
        self.assertEqual(digest(Path(self.report["retained"])), digest(self.parent))
        self.assertNotEqual(self.report["retained"], str(self.parent))
        self.report["retained"] = str(self.local)
        with self.assertRaisesRegex(ValueError, "decision changed"):
            verify_guard(self.root, self.report)

    def test_missing_channel(self):
        y = self.x.copy()
        y[:, 1] = 0
        decision = self.run_guard(y)
        self.assertEqual(decision["status"], "fail")
        self.assertIn("new silent channel", decision["reasons"])
        self.assertTrue(decision["keep_parent"])

    def test_pitch_change(self):
        y = np.column_stack([0.18 * np.sin(2 * np.pi * 225 * self.t)] * 2)
        decision = self.run_guard(y)
        self.assertEqual(decision["status"], "pass")
        self.assertFalse(decision["keep_parent"])
        self.assertEqual(self.report["retained"], str(self.local))
        levels = decision["comparison"]["previews"]
        self.assertLessEqual(abs(levels["A"]["lufs"] - levels["B"]["lufs"]), 0.2)
        (self.root / "Revision/B.wav").write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "audio changed"):
            verify_guard(self.root, self.report)

    def test_hold_survives(self):
        self.report["technical_status"] = "review"
        decision = self.run_guard(self.x * 0.95)
        self.assertTrue(decision["keep_parent"])
        self.assertEqual(decision["local_status"], "review")

    def test_parent_changed(self):
        write(self.parent, self.x * 0.9)
        with self.assertRaisesRegex(ValueError, "audio changed"):
            self.run_guard(self.x)
        self.assertFalse((self.root / "Revision").exists())
