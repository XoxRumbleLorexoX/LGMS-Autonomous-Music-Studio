"""Synthetic PCM fixtures for reversible level automation."""

import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
from scipy.io import wavfile

from bounce import digest
from structure import analyse
from transition_preview import _apply, transition_preview, verify_transition

MEDIA = shutil.which("ffmpeg") and shutil.which("ffprobe")


def fixture(rate=16000):
    t = np.arange(rate * 18) / rate
    tone = 0.115 * np.sin(2 * np.pi * 440 * t)
    x = tone * np.where((t >= 6.12) & (t < 12.12), 1, 0.25)
    return np.column_stack((x, -x / 2))


class Automation(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(
            patch.dict(os.environ, HOME=str(self.root), LGMS_AUDIO_ROOT=str(self.root))
        )
        self.src = self.root / "Mix.wav"

    def test_linked_and_local(self):
        for rate in (16000, 44100, 48000):
            x = fixture(rate)
            original = np.rint(x * 2**31).astype(np.int32)
            result = original.copy()
            edits = _apply(result, rate, analyse(x, rate, "mix"))
            self.assertEqual([e["at_s"] for e in edits], [6.12, 12.12])
            outside = np.ones(len(x), dtype=bool)
            for item in edits:
                a, b = item["start_frame"], item["end_frame"]
                outside[a:b] = False
                self.assertGreater(abs(item["before_db"]) - abs(item["after_db"]), 1.5)
                self.assertEqual(item["maximum_cut_db"], 2)
                np.testing.assert_array_equal(result[[a, b - 1]], original[[a, b - 1]])
            np.testing.assert_array_equal(result[outside], original[outside])
            self.assertTrue(np.all(abs(result) <= abs(original)))
            np.testing.assert_allclose(result[:, 1], -result[:, 0] / 2.0, atol=2)

    def test_skip(self):
        rate = 16000
        t = np.arange(12 * rate) / rate
        base = 0.1 * np.sin(2 * np.pi * 440 * t)
        for x in (
            base,
            base * np.clip(t - 5, 0.25, 1),
            base * ((t < 5) | (t > 7)),
            np.where(t < 6, base, 0.025 * np.sin(2 * np.pi * 85 * t)),
            np.where(t < 6, base, base * 0.01),
        ):
            original = np.rint(x[:, None] * 2**31).astype(np.int32)
            out = original.copy()
            self.assertFalse(_apply(out, rate, analyse(x[:, None], rate, "mix")))
            np.testing.assert_array_equal(out, original)

    @unittest.skipUnless(MEDIA, "FFmpeg required")
    def test_reject_hot_source(self):
        x = fixture()[:, 0] * 8.5
        wavfile.write(self.src, 16000, np.rint(x * 32767).astype(np.int16))
        result = transition_preview("Mix.wav")
        self.assertEqual(result["status"], "unchanged")
        self.assertIn("peak", result["reason"])
        self.assertFalse((Path(result["folder"]) / "Transition").exists())

    @unittest.skipUnless(MEDIA, "FFmpeg required")
    def test_replay(self):
        x = fixture()[:, 0]
        wavfile.write(self.src, 16000, np.rint(x * 2**31).astype(np.int32))
        sha = digest(self.src)
        result = transition_preview("Mix.wav")
        root = Path(result["folder"])
        self.assertEqual(result["status"], "preview", result)
        self.assertEqual(digest(root / "Inputs/source.wav"), sha)
        self.assertEqual(digest(self.src), sha)
        self.assertEqual(
            json.loads((root / "Transition.json").read_text())["edits"], result["edits"]
        )
        pair = result["previews"]
        self.assertLessEqual(abs(pair["A"]["lufs"] - pair["B"]["lufs"]), 0.2)
        altered = root / "Transition/Alternative.wav"
        rate, data = wavfile.read(altered)
        data[0] += 1
        wavfile.write(altered, rate, data)
        result["alternative_sha256"] = digest(altered)
        with self.assertRaisesRegex(ValueError, "replay failed"):
            verify_transition(root, sha, analyse(x[:, None], rate, "mix"), result)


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
        wavfile.write(root / "Fixture.wav", 16000, (fixture() * 32767).astype(np.int16))
        _, config = package(root, "lgms-studio-mac")
        async with (
            stdio_client(StdioServerParameters(**config)) as streams,
            ClientSession(*streams) as client,
        ):
            await client.initialize()
            response = await client.call_tool(
                "transition_preview", {"source": "Fixture.wav"}
            )
            self.assertFalse(response.isError, response.content)
            data = response.structuredContent or json.loads(response.content[0].text)
            self.assertEqual(data["status"], "preview", data)
            self.assertEqual(len(data["edits"]), 2)
