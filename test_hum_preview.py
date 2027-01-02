"""Synthetic line interference only."""

import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
from scipy.io import wavfile

import jobs
from bounce import digest
from hum_preview import _fit, hum_preview

RATE = 16000
MEDIA = shutil.which("ffmpeg") and shutil.which("ffprobe")


class Hum(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(
            patch.dict(os.environ, HOME=str(self.root), LGMS_AUDIO_ROOT=str(self.root))
        )
        self.src = self.root / "Source.wav"
        self.t = np.arange(RATE * 5 + 4000) / RATE
        self.bed = 0.18 * np.sin(2 * np.pi * 320 * self.t) + 0.05 * np.cos(
            2 * np.pi * 82 * self.t
        )

    def wave(self, hz):
        return 0.012 * np.sin(2 * np.pi * hz * self.t + 0.47)

    def save(self, x):
        wavfile.write(self.src, RATE, np.rint(x * 32767).astype(np.int16))

    def test_bypass(self):
        line = self.wave(50)
        signal = self.bed + line
        gap = signal.copy()
        gap[RATE + 500 : RATE + 560] = 0
        for x in (
            line,
            self.bed,
            self.bed + self.wave(49.9),
            self.bed + line * (self.t < 4),
            signal[: 3 * RATE],
            gap,
            self.bed + line * 6,
        ):
            self.assertIsNone(_fit(x, RATE, 50, np.hanning(RATE)))

    @unittest.skipUnless(MEDIA, "FFmpeg required")
    def test_stereo(self):
        self.save(np.column_stack((self.bed + self.wave(50) + self.wave(60), self.bed)))
        original = digest(self.src)
        result = hum_preview("Source.wav")
        root = Path(result["folder"])
        self.assertEqual(result["status"], "preview", result)
        self.assertEqual([e["hz"] for e in result["edits"]], [50, 60])
        self.assertFalse(result["applied_to_mix"])
        self.assertEqual(original, digest(self.src))
        self.assertEqual(original, digest(root / "Inputs/source.wav"))
        before = wavfile.read(self.src)[1].astype(np.int32) << 16
        after = wavfile.read(root / "Hum-source/Alternative.wav")[1]
        self.assertEqual(before.shape, after.shape)
        np.testing.assert_array_equal(before[:, 1], after[:, 1])
        np.testing.assert_array_equal(before[5 * RATE :], after[5 * RATE :])
        a, b = (abs(np.fft.rfft(x[RATE : 2 * RATE, 0])) for x in (before, after))
        for hz in (50, 60):
            self.assertAlmostEqual(b[hz] / a[hz], 0.2, places=3)
        for hz in (82, 320):
            self.assertAlmostEqual(b[hz] / a[hz], 1, places=6)
        pair = result["previews"]
        self.assertLessEqual(abs(pair["A"]["lufs"] - pair["B"]["lufs"]), 0.2)

    @unittest.skipUnless(MEDIA, "FFmpeg required")
    def test_music(self):
        self.save(self.wave(60))
        result = hum_preview("Source.wav")
        self.assertEqual(result["status"], "unchanged")
        self.assertFalse((Path(result["folder"]) / "Hum-source").exists())

    @unittest.skipUnless(MEDIA, "FFmpeg required")
    def test_lead(self):
        from production import production_pass

        self.save(self.bed)
        lead = self.root / "Lead.wav"
        wavfile.write(
            lead,
            RATE,
            np.rint(
                (0.14 * np.cos(2 * np.pi * 440 * self.t) + self.wave(50)) * 32767
            ).astype(np.int16),
        )
        result = production_pass("Source.wav", vocal="Lead.wav", vocal_chain="dry")
        self.assertEqual(set(result["hum_previews"]), {"vocal"})
        decision = result["hum_previews"]["vocal"]
        self.assertEqual(decision["status"], "preview")
        self.assertEqual(decision["source_sha256"], digest(lead))
        self.assertIn("Hum-vocal/Alternative.wav", Path(result["report"]).read_text())
        rendered = wavfile.read(Path(result["folder"]) / "Lead.wav")[1]
        np.testing.assert_allclose(
            rendered / 2**31, wavfile.read(lead)[1] / 2**15, atol=1e-6
        )

    @unittest.skipUnless(MEDIA, "FFmpeg required")
    def test_worker(self):
        self.save(self.bed + self.wave(60))
        original = digest(self.src)
        job = jobs.enqueue_production("Source.wav")["job"]
        self.assertTrue(jobs.worker())
        self.assertEqual(
            jobs.review_status(job)["state"], "complete", jobs.review_status(job)
        )
        result = jobs.review_result(job)
        page = Path(result["report"])
        self.assertIn("Hum-source/B.wav", page.read_text())
        self.assertEqual(original, digest(self.src))
        self.assertEqual(original, result["input_backups"]["source"])
        self.assertFalse(result["hum_previews"]["source"]["applied_to_mix"])
        (page.parent / "Hum-source/B.wav").write_bytes(b"corrupt")
        with self.assertRaisesRegex(ValueError, "Hum preview changed"):
            jobs.review_result(job)


@unittest.skipUnless(MEDIA, "FFmpeg required")
class Transport(unittest.IsolatedAsyncioTestCase):
    async def test_mac_launcher_config(self):
        import json

        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client

        from desktop import package

        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(
            patch.dict(os.environ, HOME=str(root), LGMS_AUDIO_ROOT=str(root))
        )
        t = np.arange(4 * RATE) / RATE
        wavfile.write(
            root / "Fixture.wav",
            RATE,
            (
                4000 * np.sin(2 * np.pi * 620 * t) + 220 * np.cos(2 * np.pi * 50 * t)
            ).astype(np.int16),
        )
        _, config = package(root, "lgms-studio-mac")
        async with (
            stdio_client(StdioServerParameters(**config)) as streams,
            ClientSession(*streams) as client,
        ):
            await client.initialize()
            result = await client.call_tool("hum_preview", {"source": "Fixture.wav"})
            self.assertFalse(result.isError, result.content)
            data = result.structuredContent or json.loads(result.content[0].text)
            self.assertEqual(data["status"], "preview", data)
            self.assertEqual(data["edits"][0]["hz"], 50)
            self.assertTrue(
                (Path(data["folder"]) / "Hum-source/Alternative.wav").exists()
            )
