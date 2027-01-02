"""Local synthetic polarity checks. No recorded audio or listener votes."""

import json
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
from polarity import _assessment, polarity_preview, verify_polarity

RATE = 16000
MEDIA = shutil.which("ffmpeg") and shutil.which("ffprobe")


def fixture():
    a = np.random.default_rng(736).integers(
        -190000000, 190000000, RATE * 4, dtype=np.int32
    )
    return np.column_stack((a, -a))


class Polarity(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(
            patch.dict(os.environ, HOME=str(self.root), LGMS_AUDIO_ROOT=str(self.root))
        )
        self.src = self.root / "Stereo.wav"

    def test_partial_last_window(self):
        x = fixture()[: 3 * RATE + 1]
        edit, reason = _assessment(x, RATE)
        self.assertIsNone(reason)
        self.assertEqual(edit["active_frames"], len(x))
        self.assertIsNone(edit["original_mono_db"])

    def test_bypass(self):
        x = fixture()
        a = x[:, 0]
        periodic = np.rint(
            100000000 * np.sin(2 * np.pi * 400 * np.arange(len(x)) / RATE)
        ).astype(np.int32)
        mixed = x.copy()
        mixed[-RATE // 4 :, 1] *= -1
        bottom = x.copy()
        bottom[5, 1] = np.iinfo(np.int32).min
        for y in (
            x[:RATE],
            x[:, :1],
            x * 0,
            mixed,
            bottom,
            np.column_stack((a, a)),
            np.column_stack((a, np.roll(-a, 2))),
            np.column_stack((periodic, -periodic)),
        ):
            self.assertIsNone(_assessment(y, RATE)[0])

    @unittest.skipUnless(MEDIA, "FFmpeg required")
    def test_exact(self):
        x = fixture()
        wavfile.write(self.src, RATE, x)
        sha = digest(self.src)
        item = polarity_preview("Stereo.wav")
        self.assertEqual(item["status"], "preview", item)
        self.assertFalse(item["applied_to_mix"])
        self.assertIsNone(item["edits"][0]["original_mono_db"])
        self.assertEqual(item["edits"][0]["alternative_mono_db"], 0.0)
        root = Path(item["folder"])
        self.assertEqual(digest(self.src), sha)
        self.assertEqual(digest(root / "Inputs/source.wav"), sha)
        folder = root / "Polarity-source"
        alt = wavfile.read(folder / "Alternative.wav")[1]
        np.testing.assert_array_equal(alt[:, 0], x[:, 0])
        np.testing.assert_array_equal(alt[:, 1], -x[:, 1])
        self.assertFalse(wavfile.read(folder / "MonoA.wav")[1].any())
        np.testing.assert_array_equal(
            wavfile.read(folder / "MonoB.wav")[1], np.rint(x[:, 0] / 2)
        )
        pair = item["previews"]
        self.assertLessEqual(abs(pair["A"]["lufs"] - pair["B"]["lufs"]), 0.2)
        alt[0, 1] += 1
        wavfile.write(folder / "Alternative.wav", RATE, alt)
        item["alternative_sha256"] = digest(folder / "Alternative.wav")
        with self.assertRaisesRegex(ValueError, "replay failed"):
            verify_polarity(root, {"source": sha}, ["source"], {"source": item})

    @unittest.skipUnless(MEDIA, "FFmpeg required")
    def test_separate_lead(self):
        from production import production_pass

        lead = self.root / "Lead.wav"
        wavfile.write(lead, RATE, fixture())
        bed = np.random.default_rng(32).integers(-1800, 1800, RATE * 4, dtype=np.int16)
        wavfile.write(self.src, RATE, bed)
        result = production_pass("Stereo.wav", vocal="Lead.wav", vocal_chain="dry")
        self.assertEqual(set(result["polarity_previews"]), {"vocal"})
        self.assertEqual(result["polarity_previews"]["vocal"]["status"], "preview")
        rendered = wavfile.read(Path(result["folder"]) / "Lead.wav")[1]
        np.testing.assert_allclose(rendered / 2**31, fixture() / 2**31, atol=1e-6)
        self.assertIn("Polarity-vocal/MonoA.wav", Path(result["report"]).read_text())

    @unittest.skipUnless(MEDIA, "FFmpeg required")
    def test_worker(self):
        x = fixture()
        x[:, 1] = (x[:, 1] * 0.85).astype(np.int32)
        wavfile.write(self.src, RATE, x)
        job = jobs.enqueue_production("Stereo.wav")["job"]
        self.assertTrue(jobs.worker())
        status = jobs.review_status(job)
        self.assertEqual(status["state"], "complete", status)
        result = jobs.review_result(job)
        record = result["polarity_previews"]["source"]
        self.assertEqual(record["status"], "preview")
        self.assertLess(record["edits"][0]["original_mono_db"], -20)
        self.assertGreater(record["edits"][0]["alternative_mono_db"], -0.1)
        page = Path(result["report"])
        self.assertIn("Polarity-source/MonoB.wav", page.read_text())
        self.assertNotIn("Polarity-source", result["retained"])
        (page.parent / "Polarity-source/MonoA.wav").write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "Polarity audio changed"):
            jobs.review_result(job)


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
        wavfile.write(root / "Fixture.wav", RATE, (fixture() >> 16).astype(np.int16))
        _, config = package(root, "lgms-studio-mac")
        async with (
            stdio_client(StdioServerParameters(**config)) as streams,
            ClientSession(*streams) as client,
        ):
            await client.initialize()
            response = await client.call_tool(
                "polarity_preview", {"source": "Fixture.wav"}
            )
            self.assertFalse(response.isError, response.content)
            data = response.structuredContent or json.loads(response.content[0].text)
            self.assertEqual(data["status"], "preview", data)
            self.assertEqual(data["edits"][0]["inverted_channel"], 2)
