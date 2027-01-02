import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
from scipy.io import wavfile

from alignment import align_captures


class Alignment(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.dict(os.environ, LGMS_AUDIO_ROOT=str(self.root)))
        self.x = np.random.default_rng(42).integers(
            -10000, 10000, (48000, 2), dtype=np.int16
        )

    def run_pair(self, a, b):
        paths = [self.root / name for name in ("a.wav", "b.wav")]
        for p, x in zip(paths, (a, b), strict=True):
            wavfile.write(p, 24000, x)
        original = [p.read_bytes() for p in paths]
        result = align_captures("a.wav", "b.wav")
        self.assertEqual([p.read_bytes() for p in paths], original)
        return result

    def test_both_directions(self):
        for lag in (137, -80):
            b = np.roll(self.x, lag, axis=0)
            r = self.run_pair(self.x, b)
            self.assertEqual(r["second_delay_samples"], lag)
            self.assertEqual(r["residual_samples"], 0)
            for name, expected in (("First.wav", self.x), ("Second.wav", b)):
                x = wavfile.read(Path(r["folder"]) / name)[1]
                delay = r["outputs"][name]["delay_samples"]
                np.testing.assert_array_equal(
                    x[delay : delay + len(expected)], expected
                )
                self.assertEqual(len(x), len(expected) + abs(lag))

    def test_ambiguous(self):
        x = self.x[:, 0]
        tone = (np.sin(np.arange(len(x)) * np.pi / 12) * 2000).astype(np.int16)
        for a, b in (
            (x, x[::-1]),
            (x, np.zeros_like(x)),
            (tone, np.roll(tone, 5)),
            (x, np.r_[np.roll(x[:24000], 5), x[24000:]]),
        ):
            r = self.run_pair(a, b)
            self.assertEqual(r["status"], "ambiguous")
            self.assertFalse(r["outputs"])

    def test_skip(self):
        for b, status in ((self.x, "already aligned"), (-self.x, "check polarity")):
            r = self.run_pair(self.x, b)
            self.assertEqual(r["status"], status)
            self.assertFalse(r["outputs"])

    def test_length(self):
        with self.assertRaisesRegex(ValueError, "equal"):
            self.run_pair(self.x, self.x[:-1])
