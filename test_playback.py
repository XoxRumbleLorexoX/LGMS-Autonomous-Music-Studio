import json
import tempfile
import unittest
from pathlib import Path

import numpy as np
from scipy.io import wavfile

from playback import PROFILES, _excerpt, render_checks, simulate, verify_checks


class Playback(unittest.TestCase):
    rate = 16000

    def tone(self, hz):
        return np.sin(np.arange(self.rate) * 2 * np.pi * hz / self.rate)[:, None] * 0.3

    def test_filter_responses(self):
        bass = self.tone(50)

        def ratio(name, x):
            return np.std(simulate(name, x, self.rate)[1000:]) / np.std(x[1000:])

        self.assertLess(ratio("Earbuds", bass), 0.05)
        self.assertGreater(ratio("Car", bass), 1.45)
        self.assertLess(ratio("Mobile", bass), 0.01)
        self.assertGreater(ratio("Mobile", self.tone(1800)), 0.97)
        self.assertGreater(ratio("Earbuds", self.tone(1000)), 0.98)
        np.testing.assert_array_equal(simulate("Headphones", bass, self.rate), bass)

    def test_echo_and_crossfeed(self):
        impulse = np.zeros((self.rate, 2))
        impulse[0, 0] = 1
        room = simulate("Room", impulse, self.rate)
        self.assertAlmostEqual(room[272, 1], 0.22)
        self.assertAlmostEqual(room[464, 1], 0.14)
        self.assertAlmostEqual(room[688, 1], 0.09)
        monitors = simulate("StudioMonitors", impulse, self.rate)
        self.assertEqual(monitors[:5, 1].max(), 0)
        self.assertGreater(monitors[5, 1], 0.08)

    def test_final_partial_window(self):
        x = np.zeros((17 * self.rate + 500, 2))
        x[-300:] = 1
        start, clip = _excerpt(x, self.rate)
        self.assertEqual(start, 2 * self.rate + 500)
        self.assertEqual(len(clip), 15 * self.rate)

    def test_silence_and_verification(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        path = root / "Master.wav"
        lead = self.tone(1000)
        stereo = np.hstack([lead, -lead])
        before = stereo.copy()
        wavfile.write(path, self.rate, (stereo * 32767).astype("int16"))
        checks = render_checks(root, stereo, self.rate, path)
        json.dumps(checks, allow_nan=False)
        self.assertEqual(set(checks["profiles"]), set(PROFILES))
        self.assertTrue(checks["profiles"]["Mobile"]["silent"])
        self.assertIsNone(checks["profiles"]["Mobile"]["change_db"])
        self.assertEqual(checks["profiles"]["Headphones"]["change_db"], 0)
        np.testing.assert_array_equal(before, stereo)
        checks["start_frame"] = 1
        with self.assertRaisesRegex(ValueError, "range"):
            verify_checks(root, checks, path)

    def test_trim(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        path = root / "Loud.wav"
        x = self.tone(45) * 3
        wavfile.write(path, self.rate, (x * 32767).astype("int16"))
        result = render_checks(root, x, self.rate, path)
        self.assertLess(result["profiles"]["Car"]["trim_db"], 0)
        for name in PROFILES:
            rate, y = wavfile.read(root / "Playback" / (name + ".wav"))
            self.assertEqual(rate, self.rate)
            self.assertLessEqual(float(np.max(abs(y.astype(float)))) / 32768, 0.951)
