"""Temporary synthetic PCM only. No human preferences are recorded."""

import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
from scipy.io import wavfile

from bounce import digest
from engineering import pcm
from vocal_context import render_context, verify_context


@unittest.skipUnless(
    shutil.which("ffprobe") and shutil.which("ffmpeg"), "FFmpeg required"
)
class Context(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.dict(os.environ, LGMS_AUDIO_ROOT=str(self.root)))
        for name in ("Inputs", "Timing", "OriginalComparison"):
            (self.root / name).mkdir()
        self.alt = self.root / "Timing/Alternative.wav"
        self.dry = self.root / "OriginalComparison/Dry.wav"
        self.bed = self.root / "Inputs/source.wav"
        t = np.arange(48000) / 16000
        wave = np.sin(2 * np.pi * 220 * t)
        self.stereo = np.column_stack((wave, wave * 0.65))
        wavfile.write(self.bed, 16000, (24000 * self.stereo).astype("int16"))
        wavfile.write(self.alt, 16000, (18000 * wave).astype("int16"))
        wavfile.write(
            self.dry,
            16000,
            (12000 * self.stereo + 5000 * np.sin(2 * np.pi * 310 * t[:, None])).astype(
                "int16"
            ),
        )

    def render(self, checkpoint=lambda s: None):
        edit = {"alternative_sha256": digest(self.alt)}
        self.report = {
            "whole_mix": {"source_sha256": digest(self.dry)},
            "input_backups": {"source": digest(self.bed)},
            "timing_preview": edit,
        }
        edit["context"] = render_context(self.root, "timing", self.report, checkpoint)
        verify_context(self.root, "timing", self.report)
        return edit["context"]

    def test_dry_stereo_sum(self):
        ctx = self.render()
        self.assertLess(ctx["trim"], 1)
        for label, expected in (
            ("A", pcm(self.dry)[1]),
            ("B", (pcm(self.bed)[1] + pcm(self.alt)[1]) * ctx["trim"]),
        ):
            _, actual = pcm(self.root / "Timing/Context" / (label + ".wav"))
            gain = 10 ** (ctx["previews"][label]["gain_db"] / 20)
            np.testing.assert_allclose(actual, expected * gain, atol=6e-7)
        ctx["previews"]["B"]["lufs"] += 1
        with self.assertRaisesRegex(ValueError, "levels"):
            verify_context(self.root, "timing", self.report)

    def test_cancelled_sum(self):
        wavfile.write(self.alt, 16000, -wavfile.read(self.bed)[1])
        self.assertEqual(self.render()["status"], "skipped")
        self.assertFalse((self.root / "Timing/Context").exists())

    def test_misaligned(self):
        wavfile.write(self.alt, 16000, np.zeros(32000, dtype="int16"))
        with self.assertRaisesRegex(ValueError, "alignment"):
            self.render()

    def test_interrupt(self):
        def stop(stage):
            if stage.endswith("preview_B"):
                raise InterruptedError()

        with self.assertRaises(InterruptedError):
            self.render(stop)
        self.assertEqual(list((self.root / "Timing").iterdir()), [self.alt])
