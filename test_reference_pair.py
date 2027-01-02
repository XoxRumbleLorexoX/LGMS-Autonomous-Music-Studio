"""Exercise actual metering and delivery with unrelated synthetic waveforms."""

import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
from scipy.io import wavfile

from bounce import digest
from engineering import loudness
from reference_pair import geometry, render_reference, verify_reference


@unittest.skipUnless(
    shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg required"
)
class Reference(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(
            patch.dict(os.environ, HOME=str(self.root), LGMS_AUDIO_ROOT=str(self.root))
        )
        self.a = self.root / "retained.wav"
        self.b = self.root / "reference.wav"
        t = np.arange(48000) / 24000
        x = np.sin(2 * np.pi * 440 * t) * 18000
        wavfile.write(self.a, 24000, np.column_stack((x, x * 0.8)).astype("int16"))
        y = np.sin(2 * np.pi * 650 * np.arange(96000) / 32000) * 1200
        wavfile.write(self.b, 32000, y.astype("int16"))
        self.stages = []

    def test_unaligned(self):
        args = self.root, self.a, self.b, digest(self.b)
        result = render_reference(*args, self.stages.append)
        self.assertEqual(
            self.stages,
            ["reference_listening", "reference_preview_A", "reference_preview_B"],
        )
        root = self.root / "ReferenceComparison"
        values = []
        for label, path in zip("AB", [self.a, self.b]):
            preview = root / (label + ".wav")
            self.assertEqual(geometry(preview), geometry(path))
            self.assertLessEqual(result["previews"][label]["gain_db"], 0)
            meter = loudness(str(preview))
            self.assertLessEqual(meter["dbtp"], -1)
            values.append(meter["lufs"])
        self.assertLessEqual(abs(values[0] - values[1]), 0.2)
        verify_reference(*args, result)
        result["previews"]["A"]["lufs"] += 2
        with self.assertRaisesRegex(ValueError, "mismatch"):
            verify_reference(*args, result)
        self.a.write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "inputs changed"):
            verify_reference(*args, result)

    def test_silence(self):
        wavfile.write(self.b, 24000, np.zeros(48000, dtype="int16"))
        args = self.root, self.a, self.b, digest(self.b)
        result = render_reference(*args, self.stages.append)
        self.assertEqual(result["status"], "unmeasurable")
        self.assertNotIn("previews", result)
        verify_reference(*args, result)
        (self.root / "ReferenceComparison").mkdir()
        with self.assertRaisesRegex(ValueError, "Unexpected"):
            verify_reference(*args, result)
