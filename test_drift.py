"""Synthetic simultaneous capture tests. The fixture uses independent linear interpolation."""

import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
from scipy import signal
from scipy.io import wavfile

from bounce import digest
from drift import drift_preview

MEDIA = shutil.which("ffmpeg") and shutil.which("ffprobe")


def pair(ppm, offset, rate=16000, extra=0):
    n = rate * 8
    t = np.arange(n)
    x = (
        signal.sosfilt(
            signal.butter(4, 0.5, output="sos"),
            np.random.default_rng(2).normal(0, 1, n),
        )
        * 1e8
    )
    y = np.interp(
        (np.arange(n + extra) - offset) / (1 + ppm * 1e-6), t, x, left=0, right=0
    )
    return x.astype(np.int32), y.astype(np.int32)


class Drift(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(
            patch.dict(os.environ, HOME=str(self.root), LGMS_AUDIO_ROOT=str(self.root))
        )

    def run_pair(self, a, b, rate=16000):
        files = [self.root / name for name in ("one.wav", "two.wav")]
        for path, x in zip(files, (a, b), strict=True):
            wavfile.write(path, rate, x)
        hashes = list(map(digest, files))
        report = drift_preview("one.wav", "two.wav")
        self.assertEqual(list(map(digest, files)), hashes)
        folder = Path(report["folder"])
        self.assertEqual(json.loads((folder / "Drift.json").read_text()), report)
        self.assertEqual(
            [
                digest(folder / "Inputs" / name)
                for name in ("source.wav", "reference.wav")
            ],
            hashes,
        )
        for name, h in report["outputs"].items():
            self.assertEqual(digest(folder / name), h)
        return report, folder

    @unittest.skipUnless(MEDIA, "FFmpeg required")
    def test_both_directions(self):
        for ppm, offset, rate, extra in [
            (90, 32, 16000, 50),
            (-80, -40, 44100, -40),
            (100, -45, 48000, 0),
        ]:
            a, b = pair(ppm, offset, rate, extra)
            if rate == 48000:
                a = np.column_stack((a, -a))
                b = np.column_stack((b, -b))
            result, root = self.run_pair(a, b, rate)
            self.assertEqual(result["status"], "alternative", result.get("reason"))
            self.assertAlmostEqual(result["drift_ppm"], ppm, delta=1)
            self.assertAlmostEqual(
                result["second_initial_delay_samples"], offset, delta=0.2
            )
            self.assertLess(result["maximum_residual_samples"], 0.25)
            fit = {x["frame"] for x in result["fit_windows"]}
            checked = {x["frame"] for x in result["validation_after"]}
            self.assertFalse(fit & checked)
            self.assertGreaterEqual(len(checked), 12)
            x, y = [
                wavfile.read(root / name)[1] for name in ("First.wav", "Second.wav")
            ]
            delay = result["first_padding_samples"]
            self.assertEqual(x.shape, y.shape)
            self.assertEqual(len(x), result["frames"])
            np.testing.assert_array_equal(x[delay : delay + len(a)], a)
            self.assertFalse(x[:delay].any())
            self.assertFalse(x[delay + len(a) :].any())
            if rate == 48000:
                np.testing.assert_array_equal(y[:, 0], -y[:, 1])
            segment = slice(delay + 500, delay + len(a) - 500)
            self.assertGreater(
                np.corrcoef(x[segment].ravel(), y[segment].ravel())[0, 1], 0.99
            )
            self.assertFalse(result["release_approved"])
            self.assertEqual(result["listening"]["status"], "matched")
            levels = result["listening"]["previews"]
            self.assertLessEqual(abs(levels["A"]["lufs"] - levels["B"]["lufs"]), 0.2)
            for label, other in (
                (
                    "A",
                    np.pad(
                        b,
                        ((delay, len(x) - len(b) - delay),) + ((0, 0),) * (b.ndim - 1),
                    ),
                ),
                ("B", y),
            ):
                sr, mixed = wavfile.read(root / (label + ".wav"))
                self.assertEqual(sr, rate)
                gain = 10 ** (levels[label]["gain_db"] / 20)
                expected = (x.astype(float) + other) * gain / 2
                np.testing.assert_allclose(mixed / 2**31, expected / 2**31, atol=3e-7)

    def test_unsafe(self):
        a, b = pair(90, 32)
        tone = (np.sin(np.arange(len(a)) * np.pi / 16) * 1e8).astype(np.int32)
        for x, y in (
            (a, a),
            (a, np.roll(a, 50)),
            (a, -b),
            (a, b[::-1]),
            (a, np.zeros_like(a)),
            (tone, np.roll(tone, 5)),
            pair(300, 5),
            (a, np.r_[b[:64000], np.roll(b[64000:], 4)]),
            (np.column_stack((a, a)), np.column_stack((b, -b))),
        ):
            result, root = self.run_pair(x, y)
            self.assertEqual(result["status"], "unchanged")
            self.assertFalse(result["outputs"])
            self.assertFalse(list(root.glob("*.wav")))

    def test_validation_rejects_single_slip(self):
        a, b = pair(90, 32)
        b[63000:65000] = np.roll(b[63000:65000], 7)
        # Shift an independent validation window rather than a training window.
        result, root = self.run_pair(a, b)
        self.assertIn("Independent windows", result["reason"])
        self.assertFalse(list(root.glob("*.wav")))

    def test_limits(self):
        a, b = pair(90, 32)
        for x, y in (
            (a[:60000], b[:60000]),
            (a, b[:-1000]),
            (a, np.column_stack((b, b))),
        ):
            with self.assertRaisesRegex(ValueError, "distinct simultaneous"):
                self.run_pair(x, y)


@unittest.skipUnless(MEDIA, "FFmpeg required")
class Transport(unittest.IsolatedAsyncioTestCase):
    async def test_stdio(self):
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client

        from desktop import package

        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(
            patch.dict(os.environ, HOME=str(root), LGMS_AUDIO_ROOT=str(root))
        )
        for name, x in zip(("A.wav", "B.wav"), pair(80, 24), strict=True):
            wavfile.write(root / name, 16000, (x >> 16).astype(np.int16))
        _, config = package(root, "lgms-studio-mac")
        async with (
            stdio_client(StdioServerParameters(**config)) as streams,
            ClientSession(*streams) as client,
        ):
            await client.initialize()
            response = await client.call_tool(
                "drift_preview", {"first": "A.wav", "second": "B.wav"}
            )
            self.assertFalse(response.isError, response.content)
            result = response.structuredContent or json.loads(response.content[0].text)
            self.assertEqual(result["status"], "alternative", result.get("reason"))
            self.assertTrue((Path(result["folder"]) / "Second.wav").is_file())
