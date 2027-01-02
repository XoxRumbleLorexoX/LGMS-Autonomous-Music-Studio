"""Synthetic timing fixtures, local MCP transport and no real listener evidence."""

import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
from scipy.io import wavfile

from test_vocal_review import save, tone
from timing_preview import _move, timing_preview, verify_timing
from vocal_review import analyse_lead

MEDIA = shutil.which("ffmpeg") and shutil.which("ffprobe")


def move(a, b, rate):
    lead = np.rint(a * 2**31).astype("int32")
    guide = np.rint(b * 2**31).astype("int32")
    events = analyse_lead(a, rate, b)["entries"]["events"]
    return _move(lead, guide, rate, events, lambda _: None)


class Timing(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(
            patch.dict(os.environ, HOME=str(self.root), LGMS_AUDIO_ROOT=str(self.root))
        )

    def test_both_directions(self):
        for rate in (16000, 24000, 44100, 48000):
            for delay in (0.12, -0.08):
                with self.subTest(rate=rate, delay=delay):
                    x = tone(220, delay, rate)
                    stereo = np.column_stack((x, -0.5 * x))
                    out, edits, _, reason = move(stereo, tone(rate=rate), rate)
                    self.assertIsNone(reason)
                    self.assertEqual(len(edits), 1)
                    e = edits[0]
                    self.assertEqual(e["before_ms"], round(delay * 1000))
                    self.assertEqual(e["after_ms"], 40 if delay > 0 else -20)
                    original = np.rint(stereo * 2**31).astype("int32")
                    np.testing.assert_array_equal(
                        original[np.any(original != 0, axis=1)],
                        out[np.any(out != 0, axis=1)],
                    )
                    self.assertEqual(out.shape, original.shape)

    def test_multiple(self):
        x = np.vstack((tone(delay=0.12), tone(delay=-0.08)))
        y = np.vstack((tone(), tone()))
        out, edits, _, reason = move(x, y, 24000)
        self.assertIsNone(reason)
        self.assertEqual([e["after_ms"] for e in edits], [40, -20])
        self.assertEqual(out.shape, x.shape)

    def test_keep_unsafe(self):
        x = tone(delay=0.12)
        y = tone()
        shorter = y.copy()
        shorter[-40000:] = 0
        interrupted = y.copy()
        interrupted[45000:50000] = 0
        for a, b in (
            (x + 1e-7, y),
            (x, shorter),
            (x, interrupted),
            (tone(delay=0.2), y),
            (x, x),
        ):
            out, edits, _, _ = move(a, b, 24000)
            self.assertFalse(edits)
            np.testing.assert_array_equal(out, np.rint(a * 2**31).astype("int32"))

    def test_recheck_rollback(self):
        x = tone(delay=0.12)
        with patch(
            "timing_preview._detect",
            side_effect=[np.array([54]), np.array([48]), np.array([54])],
        ):
            out, edits, _, reason = move(x, tone(), 24000)
        self.assertFalse(edits)
        self.assertIn("recheck", reason)
        np.testing.assert_array_equal(out, np.rint(x * 2**31).astype("int32"))

    @unittest.skipUnless(MEDIA, "FFmpeg required")
    def test_standalone(self):
        a, b = self.root / "lead.wav", self.root / "guide.wav"
        save(a, tone(delay=-0.08))
        save(b, tone())
        before = a.read_bytes(), b.read_bytes()
        result = timing_preview(str(a), str(b))
        folder = Path(result["folder"])
        evidence = json.loads((folder / "Timing.json").read_text())
        self.assertEqual(evidence["status"], "preview")
        self.assertFalse(evidence["applied_to_mix"])
        self.assertEqual(before, (a.read_bytes(), b.read_bytes()))
        self.assertEqual(
            before,
            (
                (folder / "Inputs/source.wav").read_bytes(),
                (folder / "Inputs/guide.wav").read_bytes(),
            ),
        )
        _, original = wavfile.read(a)
        _, alternative = wavfile.read(folder / "Timing/Alternative.wav")
        np.testing.assert_array_equal(
            original[original != 0].astype("int32") << 16, alternative[alternative != 0]
        )
        self.assertLessEqual(
            abs(evidence["previews"]["A"]["lufs"] - evidence["previews"]["B"]["lufs"]),
            0.2,
        )
        evidence["edits"][0]["after_ms"] = -200
        with self.assertRaisesRegex(ValueError, "Invalid timing decision"):
            verify_timing(
                folder,
                {"vocal": result["vocal_sha256"], "guide": result["guide_sha256"]},
                evidence,
            )

    def test_unshifted(self):
        save(self.root / "a.wav", tone())
        save(self.root / "b.wav", tone())
        result = timing_preview("a.wav", "b.wav")
        self.assertEqual(result["status"], "unchanged")
        self.assertFalse((Path(result["folder"]) / "Timing").exists())


@unittest.skipUnless(MEDIA, "FFmpeg required")
class Transport(unittest.IsolatedAsyncioTestCase):
    async def test_tool(self):
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client

        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        save(root / "a.wav", tone(delay=0.12))
        save(root / "b.wav", tone())
        config = StdioServerParameters(
            command=sys.executable,
            args=[str(Path(__file__).with_name("studio.py").resolve())],
            env={**os.environ, "HOME": str(root), "LGMS_AUDIO_ROOT": str(root)},
        )
        async with stdio_client(config) as streams, ClientSession(*streams) as client:
            await client.initialize()
            result = await client.call_tool(
                "timing_preview", {"source": "a.wav", "guide": "b.wav"}
            )
            self.assertFalse(result.isError, result.content)
            data = result.structuredContent or json.loads(result.content[0].text)
            self.assertEqual(data["status"], "preview")
            self.assertEqual(data["edits"][0]["after_ms"], 40)
            self.assertTrue((Path(data["folder"]) / "Timing/Alternative.wav").is_file())
