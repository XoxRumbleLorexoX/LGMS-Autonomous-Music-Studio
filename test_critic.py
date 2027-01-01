import os
import shutil
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

import numpy as np

from critic import compare_sections, evaluate
from engineering import loudness
from selection import select_master


class Critic(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        env = patch.dict(os.environ, LGMS_AUDIO_ROOT=tmp.name)
        env.start()
        self.addCleanup(env.stop)
        self.a = self.root / "a.wav"
        self.b = self.root / "b.wav"
        self.tone = np.round(
            500000 * np.sin(np.arange(44100 * 4) * 2 * np.pi * 440 / 44100)
        ).astype("<i4")
        self.write(self.a, self.tone, self.tone)

    def write(self, path, left, right):
        with wave.open(str(path), "wb") as f:
            f.setparams((2, 3, 44100, 0, "NONE", "PCM"))
            pcm = np.column_stack((left, right)).astype("<i4")
            f.writeframes(pcm.view(np.uint8).reshape(-1, 4)[:, :3].tobytes())

    def test_events(self):
        right = self.tone.copy()
        right[44100:88200] *= -1
        right[88200:132300] = 0
        self.write(self.b, self.tone, right)
        events = compare_sections(self.a, self.b, 0)
        self.assertEqual(
            {(e["issue"], e["second"]) for e in events},
            {
                ("mono cancellation", 1),
                ("negative waveform correlation", 1),
                ("level shift", 2),
            },
        )
        source = {"dbtp": -6, "lufs": -21, "lra": 6}
        candidate = {"dbtp": -2, "lufs": -16, "lra": 6, "silent_channel": False}
        decision = evaluate(
            self.a,
            self.b,
            {
                "source": source,
                "candidate": candidate,
                "target_lufs": -16,
                "ceiling_dbtp": -1,
                "failures": [],
                "review": [],
            },
        )
        self.assertFalse(decision["promote"])

    def test_transparent(self):
        self.write(self.b, self.tone * 2, self.tone * 2)
        self.assertEqual(compare_sections(self.a, self.b, 6.02), [])

    @unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg required")
    def test_already_compliant(self):
        target = loudness(str(self.a))["lufs"]
        report = select_master(self.a, self.b, target, lambda stage: None)
        self.assertEqual(report["selected_file"], "Premaster.wav")
        self.assertEqual(report["passes"], 0)
        self.assertEqual(self.a.read_bytes(), self.b.read_bytes())

    @unittest.skipUnless(
        shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg required"
    )
    def test_regression(self):
        def damaged(source, destination, target):
            right = self.tone.copy()
            right[44100:88200] *= -1
            self.write(destination, self.tone, right)
            return {"passes": 1}

        with (
            patch("selection.master_bounce", side_effect=damaged),
            patch("selection.loudness", return_value={"dbtp": 0, "lufs": -28}),
        ):
            report = select_master(self.a, self.b, -16, lambda stage: None)
        self.assertEqual(report["selected_file"], "Premaster.wav")
        self.assertEqual(report["selected_sha256"], report["source_sha256"])
        self.assertGreater(report["trials"][0]["event_count"], 0)

    @unittest.skipUnless(
        shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg required"
    )
    def test_two_rejected_strategies(self):
        # Simulate delivery failure in both strategies, keeping the first audition for inspection.
        with (
            patch(
                "selection.evaluate",
                return_value={"promote": False, "reasons": ["miss"], "event_count": 0},
            ),
            patch(
                "selection.master_bounce",
                side_effect=ValueError("Master failed release thresholds"),
            ) as second,
        ):
            report = select_master(self.a, self.b, -16, lambda stage: None)
        self.assertEqual(len(report["trials"]), 2)
        self.assertEqual(report["selected_file"], "Premaster.wav")
        self.assertEqual(report["technical_status"], "review")
        second.assert_called_once()
