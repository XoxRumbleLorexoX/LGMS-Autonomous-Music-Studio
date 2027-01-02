"""Synthetic stems, deliberate phase regressions and actual delivery paths."""

import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
from scipy.io import wavfile

from diagnosis import diagnose
from outcome import HOLD, check_windows, stem_review
from production import _write, production_pass


class Outcomes(unittest.TestCase):
    rate = 24001

    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(
            patch.dict(
                os.environ, HOME=str(self.folder), LGMS_AUDIO_ROOT=str(self.folder)
            )
        )
        t = np.arange(self.rate * 4)[:, None] / self.rate
        self.bed = 0.15 * np.sin(2 * np.pi * 2380 * t)
        self.voice = 0.06 * np.sin(2 * np.pi * 2580 * t)
        self.slice = slice(
            self.rate * 2 + self.rate // 4, self.rate * 2 + self.rate // 2
        )

    def write(self, bed, voice):
        _write(self.folder / "Backing.wav", self.rate, bed)
        _write(self.folder / "Lead.wav", self.rate, voice)

    def test_band_reduced(self):
        self.bed[self.slice] *= 1.5
        cues = diagnose(self.bed, self.rate, self.voice)
        self.write(self.bed * 0.8, self.voice)
        result = stem_review(self.folder, cues, self.rate, self.bed, self.voice)
        self.assertEqual(result["alert_count"], 0)
        item = result["windows"][0]
        self.assertEqual(item["status"], "reduced")
        self.assertAlmostEqual(item["before"] - item["after"], 1.94, places=1)
        self.assertEqual(item["start_s"], 2.25)
        json.dumps(result, allow_nan=False)

    def test_lost_vocal(self):
        cues = diagnose(self.bed, self.rate, self.voice)
        self.write(self.bed, self.voice * 0)
        item = stem_review(self.folder, cues, self.rate, self.bed, self.voice)[
            "windows"
        ][0]
        self.assertEqual(item["status"], "inconclusive")
        self.assertIsNone(item["after"])
        alerts = stem_review(self.folder, cues, self.rate, self.bed, self.voice)[
            "alerts"
        ]
        self.assertEqual(alerts[0]["issue"], "lead_level_loss")

    def test_bus_compensation(self):
        self.write(self.bed * 0.25, self.voice * 0.25)
        report = stem_review(
            self.folder, {"findings": []}, self.rate, self.bed, self.voice, -12.0412
        )
        self.assertEqual(report["alert_count"], 0)

    def test_new_cancellation_without_prior_findings(self):
        lead = self.voice.copy()
        lead[self.slice] = -self.bed[self.slice] * 0.95
        self.write(self.bed, lead)
        result = stem_review(
            self.folder, {"findings": []}, self.rate, self.bed, self.voice
        )
        self.assertEqual(result["alert_count"], 1)
        self.assertEqual(result["alerts"][0]["start_s"], 2.25)
        self.assertEqual(result["alerts"][0]["channel"], 1)

    def test_fold_down(self):
        bed = np.tile(self.bed, (1, 2))
        after = bed.copy()
        after[self.slice, 1] *= -1
        self.write(after, np.zeros_like(bed))
        cue = stem_review(
            self.folder, {"findings": []}, self.rate, bed, np.zeros_like(bed)
        )
        self.assertEqual(cue["alerts"][0]["issue"], "mono_loss")

    def test_gain_does_not_repair(self):
        x = self.bed.copy()
        x[:6] = 1
        cue = diagnose(x, self.rate)
        recheck = check_windows(cue, self.rate, len(x), {"mix": x * 0.7})
        self.assertEqual(recheck[0]["status"], "below threshold")
        self.assertEqual(recheck[0]["before"], 6)
        self.assertEqual(recheck[0]["after"], 0)
        with self.assertRaises(ValueError):
            check_windows(cue, self.rate, len(x), {"mix": x[:-1]})

    def test_tone(self):
        x = np.sin(2 * np.pi * 50 * np.arange(self.rate * 4)[:, None] / self.rate) * 0.1
        cue = diagnose(x, self.rate)
        recheck = check_windows(cue, self.rate, len(x), {"mix": x * 0.5})[0]
        self.assertEqual(recheck["status"], "listen")
        self.assertAlmostEqual(recheck["after"] - recheck["before"], -6.02, places=1)

    @unittest.skipUnless(
        shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg required"
    )
    def test_delivery_hold(self):
        from production import _vocal_mix

        for name, x in (("a", self.bed), ("b", self.voice)):
            wavfile.write(
                self.folder / (name + ".wav"),
                24000,
                (x[:96000] * 32767).astype("int16"),
            )

        def inject(b, v, r, stems, **kwargs):
            mix, info = _vocal_mix(b, v, r, stems, **kwargs)
            region = slice(24000, 30000)
            stems["Lead"][region] = -stems["Backing"][region] * 0.6
            mix[region] = stems["Lead"][region] + stems["Backing"][region]
            return mix, info

        with patch("production._vocal_mix", side_effect=inject):
            result = production_pass("a.wav", vocal="b.wav")
        self.assertEqual(Path(result["retained"]).name, "Dry.wav")
        self.assertIn(HOLD, result["priorities"])
        self.assertEqual(result["outcomes"]["alerts"][0]["start_s"], 1)
        self.assertIn("Original balance retained", Path(result["report"]).read_text())
