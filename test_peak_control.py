import json
import os
import shutil
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

import numpy as np

from critic import _samples
from engineering import loudness
from peak_control import envelope, limit_peaks
from review import audition, verify_trials


def write24(path, values, rate):
    with wave.open(str(path), "wb") as f:
        f.setparams((values.shape[1], 3, rate, 0, "NONE", "PCM"))
        f.writeframes(
            np.rint(values * 8388608)
            .astype("<i4")
            .view(np.uint8)
            .reshape(-1, 4)[:, :3]
            .tobytes()
        )


class Linked(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.src = self.root / "source.wav"
        self.dst = self.root / "limited.wav"
        self.enterContext(
            patch.dict(os.environ, HOME=str(self.root), LGMS_AUDIO_ROOT=str(self.root))
        )
        self.rate = 24000

    def test_preserve_stereo_and_boundaries(self):
        n = self.rate
        x = np.full((2 * n + 371, 2), 0.125)
        x[:, 1] *= -0.5
        for t in (0, n - 2, n + 1, 2 * n, len(x) - 1):
            x[t] = (0.75, -0.375)
        write24(self.src, x, n)
        expected = envelope(x, n, 3)
        info = limit_peaks(self.src, self.dst, 3)
        with wave.open(str(self.dst)) as stream:
            self.assertEqual(stream.getnframes(), len(x))
            out = _samples(stream, len(x))
        np.testing.assert_allclose(
            out, x * 10 ** ((3 - expected[:, None]) / 20), atol=1 / 8388608
        )
        np.testing.assert_allclose(out[:, 0], -2 * out[:, 1], atol=2 / 8388608)
        self.assertLessEqual(info["maximum_reduction_db"], 3)
        self.assertGreater(info["affected_fraction"], 0)
        self.assertLess(expected[n - 500], expected[n])
        self.assertGreater(expected[n + 400], 0)
        with self.assertRaises(FileExistsError):
            limit_peaks(self.src, self.dst, 3)

    def test_refuse(self):
        with self.assertRaisesRegex(ValueError, "correction"):
            envelope(np.ones((48000, 1)), 24000, 5)

    @unittest.skipUnless(
        shutil.which("ffmpeg") and shutil.which("ffprobe"), "Media tools required"
    )
    def test_master(self):
        n = self.rate
        x = 0.08 * np.sin(np.arange(n * 4) * 2 * np.pi * 440 / n)
        x[n] = 0.45
        write24(self.src, x[:, None], n)
        saved = self.src.read_bytes()
        baseline = loudness(str(self.src))
        target = baseline["lufs"] - baseline["dbtp"] + 0.5
        outcome = audition(str(self.src), target)
        report = json.loads((Path(outcome["folder"]) / "Review.json").read_text())
        self.assertEqual(report["trials"][0]["method"], "linked peaks")
        self.assertEqual(report["selected_file"], "Candidate.wav", report)
        self.assertEqual(report["passes"], 1)
        self.assertLessEqual(report["candidate"]["dbtp"], -1)
        self.assertLessEqual(abs(report["candidate"]["lufs"] - target), 0.5)
        self.assertEqual(saved, self.src.read_bytes())

    @unittest.skipUnless(
        shutil.which("ffmpeg") and shutil.which("ffprobe"), "Media tools required"
    )
    def test_second_render_and_tamper(self):
        n = self.rate
        x = 0.04 * np.sin(np.arange(n * 3) * 2 * np.pi * 440 / n)
        write24(self.src, x[:, None], n)

        def miss(source, path, level):
            with wave.open(str(source)) as src:
                values = _samples(src, src.getnframes())
            write24(path, values * 1.5, n)

        with (
            patch("selection._render_level", side_effect=miss) as run,
            patch(
                "selection._options", return_value=["loudnorm", "corrected loudnorm"]
            ),
        ):
            output = audition(str(self.src), -16)
        self.assertEqual(run.call_count, 2)
        self.assertEqual(output["stop_reason"], "two unsuccessful revisions")
        self.assertEqual(output["selected_file"], "Premaster.wav")
        folder = Path(output["folder"])
        report = json.loads((folder / "Review.json").read_text())
        self.assertEqual(report["passes"], 2)
        for trial in report["trials"]:
            self.assertFalse(trial["promote"])
            self.assertEqual(trial["compared_to"], report["source_sha256"])
        for prefix in ("", "Earlier"):
            a, b = [
                loudness(str(folder / (prefix + label + ".wav")))["lufs"]
                for label in "AB"
            ]
            self.assertLessEqual(abs(a - b), 0.2)
        verify_trials(folder, report)
        (folder / "EarlierB.wav").write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "trial changed"):
            verify_trials(folder, report)
