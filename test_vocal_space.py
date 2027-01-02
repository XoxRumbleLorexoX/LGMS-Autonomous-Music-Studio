"""Measure multitone synthetic fixtures independently of the processing controls."""

import json
import unittest

import numpy as np

from listening import _pattern, freeze_policy
from production import _vocal_mix
from vocal_space import make_space, verify_controls


class Space(unittest.TestCase):
    def setUp(self):
        self.rate = 24000
        self.t = np.arange(4 * self.rate) / self.rate

    def tone(self, hz):
        return np.sin(2 * np.pi * hz * self.t)[:, None]

    def test_four_bands_and_bass(self):
        for idx, (bed, lead) in enumerate(
            ((1250, 1350), (1800, 1975), (2800, 2500), (3700, 3975))
        ):
            with self.subTest(hz=bed):
                x = (
                    0.16 * self.tone(bed)
                    + 0.18 * self.tone(75)
                    + 0.09 * self.tone(6050)
                )
                x = np.column_stack((x, -0.7 * x)).astype("float32")
                y = 0.05 * self.tone(lead)
                y[: self.rate] = 0
                y[-self.rate :] = 0
                before = x.copy()
                out, evidence = make_space(x, y, self.rate)
                verify_controls(evidence)
                json.dumps(evidence, allow_nan=False)
                np.testing.assert_array_equal(x, before)
                np.testing.assert_array_equal(
                    out[: self.rate // 2], x[: self.rate // 2]
                )
                np.testing.assert_allclose(out[:, 1], -0.7 * out[:, 0], atol=1e-7)
                band = evidence["bands"][idx]
                self.assertEqual(band["event_count"], 1)
                start, end = band["first_events"][0]
                self.assertTrue(0.96 <= start <= 1.08)
                self.assertTrue(3 < end < 3.3)
                self.assertLessEqual(evidence["maximum_backing_reduction_db"], 2.5)

                def measure(segment):
                    return abs(
                        np.fft.rfft(
                            segment[self.rate * 2 : self.rate * 3, 0].astype(float)
                        )
                    )

                first, last = measure(x), measure(out)
                for hz in (75, 6050, bed):
                    change = 20 * np.log10(last[hz] / first[hz])
                    self.assertAlmostEqual(change, -2.5 if hz == bed else 0, delta=0.01)
                residual = np.max(np.abs(out[-self.rate // 4 :] - x[-self.rate // 4 :]))
                self.assertLess(residual, 0.0002)
                self.assertLess(np.max(np.abs(np.diff(out[:, 0] - x[:, 0]))), 0.05)

    def test_unrelated_bands_and_quiet(self):
        x = (self.tone(1400) * 0.13).astype("float32")
        for y in (
            self.tone(1650) * 0.05,
            self.tone(1350) * 0.15,
            self.tone(1350) * 0.0001,
            np.zeros_like(x),
        ):
            out, details = make_space(x, y, self.rate)
            verify_controls(details)
            self.assertEqual(details["maximum_backing_reduction_db"], 0)
            np.testing.assert_array_equal(out, x)

    def test_unusual_rate_and_partial_tail(self):
        for rate in (16000, 44100, 48000, 96000, 24001):
            t = np.arange(rate + 1)[:, None] / rate
            x = 0.18 * np.sin(2 * np.pi * 1600 * t)
            voice = 0.04 * np.sin(2 * np.pi * 1800 * t)
            out, detail = make_space(x, np.column_stack([voice, -voice]), rate)
            self.assertEqual(out.shape, x.shape)
            self.assertTrue(np.isfinite(out).all())
            self.assertGreater(detail["bands"][1]["peak_cut_db"], 2)
            verify_controls(detail)

    def test_invalid(self):
        x = self.tone(2000)
        with self.assertRaises(ValueError):
            make_space(x, x[:-1], self.rate)
        x[100] = np.nan
        with self.assertRaises(ValueError):
            make_space(x, x, self.rate)

    def test_evidence(self):
        _, e = make_space(0.15 * self.tone(2400), 0.05 * self.tone(2500), self.rate)
        e["bands"][2]["first_events"][0] = [3, 1]
        with self.assertRaisesRegex(ValueError, "intervals"):
            verify_controls(e)
        e["maximum_backing_reduction_db"] = 3.5
        with self.assertRaisesRegex(ValueError, "reduction"):
            verify_controls(e)

    def test_legacy(self):
        bed = 0.14 * self.tone(1400)
        voice = 0.05 * self.tone(1650)
        _, legacy = _vocal_mix(bed, voice, self.rate, processor="broadband")
        _, new = _vocal_mix(bed, voice, self.rate)
        self.assertGreater(legacy["maximum_backing_reduction_db"], 0)
        self.assertEqual(new["maximum_backing_reduction_db"], 0)
        self.assertEqual(
            freeze_policy({}, "")["vocal_policy"]["processor"], "selective"
        )

    def test_separate_choices(self):
        rows = []
        for i in range(6):
            ctx = {"style": "rnb", "inputs": [f"x{i}", f"y{i}"], "expected": ["a", "b"]}
            if i >= 3:
                ctx["processor"] = "selective"
            rows.append(
                {
                    "choice": "A" if i < 3 else "B",
                    "id": str(i),
                    "evidence": json.dumps(
                        {"vocal_trial": ctx, "sha": ["a", "b"], "order": [0, 1]}
                    ),
                }
            )
        self.assertEqual(
            _pattern(rows, "rnb", processor="selective")["recommendation"], "adaptive"
        )
        self.assertEqual(
            _pattern(rows, "rnb", processor="broadband")["recommendation"], "dry"
        )
