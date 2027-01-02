import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
from scipy.io import wavfile

from dynamics import deess, dynamic_eq, process, _split_bands, _multiband, multiband_compress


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

    def test_quiet_stereo(self):
        quiet = np.column_stack((self.x * 0.08, self.x * 0.04))
        legacy, _ = deess(quiet, self.rate, level_aware=False)
        np.testing.assert_array_equal(legacy, quiet)
        out, stats = deess(quiet, self.rate)
        self.assertGreater(stats["applied_peak_cut_db"], 2.9)
        self.assertGreater(stats["trial_high_reduction_db"], 2)

        # Check the centre of the burst independently of the detector.
        def spectrum(x):
            return abs(np.fft.rfft(x[26400:31200, 0]))

        ratio = spectrum(out)[[260, 1320]] / spectrum(quiet)[[260, 1320]]
        self.assertAlmostEqual(ratio[0], 1, places=3)
        self.assertLess(ratio[1], 0.8)
        self.assertLess(abs(stats["trial_body_delta_db"]), 0.05)
        np.testing.assert_allclose(out[:, 1], out[:, 0] * 0.5, atol=1e-7)

    def test_unrelated_quiet_burst(self):
        quiet = self.x * 0.08
        quiet[self.rate // 2 :] = (self.ess[self.rate // 2 :] * 0.08)[:, None]
        out, stats = deess(quiet, self.rate)
        self.assertLess(stats["near_body_threshold_db"], -40)
        np.testing.assert_array_equal(out, quiet)

    def test_trial_guard(self):
        for changes in [(-2, -1), (-0.1, 0)]:
            with patch("dynamics._trial_delta", side_effect=changes):
                out, stats = deess(self.x, self.rate)
            self.assertFalse(stats["applied"])
            self.assertEqual(stats["applied_peak_cut_db"], 0)
            np.testing.assert_array_equal(out, self.x)

    def test_16k_noise(self):
        rate = 16000
        t = np.arange(3 * rate) / rate
        from scipy import signal

        burst = signal.sosfilt(
            signal.butter(4, [5600, 6900], btype="bandpass", fs=rate, output="sos"),
            np.random.default_rng(42).normal(size=len(t)),
        )
        voice = 0.008 * np.sin(2 * np.pi * 900 * t) + 0.04 * burst * (
            (t > 1) & (t < 1.25)
        )
        out, stats = deess(voice.astype("float32")[:, None], rate)
        self.assertTrue(stats["applied"])
        self.assertGreater(stats["trial_high_reduction_db"], 1.5)
        self.assertTrue(np.isfinite(out).all())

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

    def test_complementary_split(self):
        x = np.random.default_rng(7).normal(size=(self.rate * 5 + 7, 2)).astype("float32")
        splits = [90, 400, 1800, 5500]
        np.testing.assert_allclose(sum(_split_bands(x, self.rate, splits)), x, atol=1e-6)
        bypass = dict(threshold_db=-30, ratio=1, max_cut_db=4, attack_ms=5, release_ms=60)
        y, stats = _multiband(x, self.rate, splits, [bypass] * 5)
        np.testing.assert_array_equal(y, x)
        self.assertTrue(all(b["event_count"] == 0 for b in stats))

    def test_crossover_reduction(self):
        band = dict(threshold_db=-36, ratio=5, max_cut_db=6, attack_ms=4, release_ms=90)
        x = np.column_stack((self.x, -self.x * 0.25))
        y, stats = _multiband(x, self.rate, [400, 3500], [
            band, dict(band, ratio=1), band
        ])
        self.assertEqual(stats[1]["peak_cut_db"], 0)
        self.assertAlmostEqual(stats[2]["first_events"][0][0], 1, delta=0.02)
        np.testing.assert_allclose(y[:, 1], -y[:, 0] * 0.25, atol=1e-7)
        def peaks(a):
            return abs(np.fft.rfft(a[26400:31200, 0]))[[260, 1320]]
        np.testing.assert_allclose(peaks(y) / peaks(x), [1, 10**(-6/20)], atol=0.01)

    def test_crossover_rejects_invalid_controls(self):
        band = dict(threshold_db=-30, ratio=2, max_cut_db=4, attack_ms=5, release_ms=60)
        for edges, values in [
            ([], [band]), ([900, 500], [band]*3), ([12000], [band]*2),
            ([500], [band]), ([500], [band, dict(band, ratio=True)]),
            ([500], [band, dict(band, attack_ms=float("nan"))]),
            ([500], [band, dict(band, release_ms=1)]),
        ]:
            with self.assertRaises(ValueError):
                _multiband(self.x, self.rate, edges, values)

    def test_multiband_file(self):
        import hashlib
        band = dict(threshold_db=-30, ratio=2, max_cut_db=4, attack_ms=5, release_ms=60)
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, LGMS_AUDIO_ROOT=folder):
            src = Path(folder) / "in.wav"
            wavfile.write(src, self.rate, (self.x * 32767).astype("int16"))
            before = src.read_bytes()
            args = ("in.wav", "out.wav", [3500], [band, band])
            result = multiband_compress(*args)
            dst = Path(result["output"])
            self.assertEqual(hashlib.sha256(dst.read_bytes()).hexdigest(), result["sha256"])
            self.assertEqual(result["frames"], len(self.x))
            with self.assertRaises(ValueError):
                multiband_compress(*args)
            self.assertEqual(before, src.read_bytes())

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
