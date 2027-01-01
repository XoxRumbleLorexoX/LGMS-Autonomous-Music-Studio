import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
from scipy.io import wavfile

from dynamics import deess, dynamic_eq, process


class Dynamics(unittest.TestCase):
    def setUp(self):
        self.rate = 24000
        t = np.arange(3 * self.rate) / self.rate
        self.body = 0.11 * np.sin(2 * np.pi * 1300 * t)
        self.ess = 0.25 * np.sin(2 * np.pi * 6600 * t) * ((t > 1) & (t < 1.4))
        self.x = (self.body + self.ess).astype("float32")[:, None]
        self.band = {
            "low_hz": 5100,
            "high_hz": 9600,
            "ratio": 4,
            "threshold_db": -32,
            "max_cut_db": 6,
        }

    def test_deess(self):
        output, stats = deess(self.x, self.rate)
        self.assertEqual(output.shape, self.x.shape)
        self.assertGreater(stats["peak_cut_db"], 2.9)
        self.assertLessEqual(stats["peak_cut_db"], 3)
        self.assertAlmostEqual(stats["first_events"][0][0], 1, delta=0.02)
        np.testing.assert_allclose(output[2000:18000], self.x[2000:18000], atol=1e-7)
        region = slice(26000, 32000)
        change = output[region, 0] - self.body[region]
        self.assertLess(np.linalg.norm(change) / np.linalg.norm(self.ess[region]), 0.75)
        self.assertEqual(
            np.argmax(np.correlate(output[:1200, 0], self.x[:1200, 0], "full")), 1199
        )

    def test_sustained_bypass(self):
        tone = np.sin(2 * np.pi * 6500 * np.arange(self.rate * 2) / self.rate).astype(
            "float32"
        )[:, None]
        out, report = deess(tone, self.rate)
        self.assertFalse(report["applied"])
        np.testing.assert_array_equal(out, tone)

    def test_ratio_and_stereo(self):
        stereo = np.column_stack((self.x, self.x * 0.5))
        bypass, _ = process(stereo, self.rate, [dict(self.band, ratio=1)])
        np.testing.assert_array_equal(bypass, stereo)
        band = dict(self.band, low_hz=1000, high_hz=1900, max_cut_db=2)
        out, stats = process(stereo, self.rate, [band, self.band])
        np.testing.assert_allclose(out[:, 1], out[:, 0] * 0.5, atol=1e-6)
        self.assertGreater(stats[0]["peak_cut_db"], 1.9)
        self.assertGreater(stats[1]["peak_cut_db"], 5.9)

    def test_bad(self):
        for bands in (
            [],
            [self.band, self.band],
            [dict(self.band, high_hz=12000)],
            [dict(self.band, ratio=float("nan"))],
        ):
            with self.assertRaises(ValueError):
                process(self.x, self.rate, bands)

    def test_file(self):
        with (
            tempfile.TemporaryDirectory() as folder,
            patch.dict(os.environ, LGMS_AUDIO_ROOT=folder),
        ):
            src = Path(folder) / "in.wav"
            wavfile.write(src, self.rate, (self.x * 32767).astype("int16"))
            before = src.read_bytes()
            result = dynamic_eq("in.wav", "out.wav", [self.band])
            self.assertEqual(result["frames"], len(self.x))
            self.assertEqual(before, src.read_bytes())
            with self.assertRaises(ValueError):
                dynamic_eq("in.wav", "out.wav", [self.band])

    def test_reject_bad_stem_sum(self):
        from production import _check_stems

        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            for name in ("Lead", "VocalMix", "Backing"):
                wavfile.write(
                    folder / (name + ".wav"),
                    self.rate,
                    np.full(self.rate, 4000000, dtype="int32"),
                )
            with self.assertRaisesRegex(ValueError, "reconstruct"):
                _check_stems(folder, self.rate)
