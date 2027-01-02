import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from scipy.io import wavfile

import room
from engineering import pcm
from room import convolution_reverb as render


class Rooms(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(
            patch.dict(os.environ, LGMS_AUDIO_ROOT=str(self.root), HOME=str(self.root))
        )
        self.src = self.root / "s.wav"
        self.ir = self.root / "i.wav"
        self.dst = self.root / "out.wav"
        x = np.zeros(68000, dtype=np.int16)
        x[[0, 65535, 65536, -1]] = 30000
        wavfile.write(self.src, 16000, x)
        wavfile.write(
            self.ir, 16000, np.array([[12000, 0], [0, 9000], [5000, -3000]], np.int16)
        )

    def test_two_blocks_and_tail(self):
        original = self.src.read_bytes()
        args = {"impulse": "i.wav", "predelay_ms": 0, "return_db": 0}
        wet = render("s.wav", "wet.wav", wet_only=True, **args)
        mix = render("s.wav", "out.wav", **args)
        self.assertLess(mix["safety_trim_db"], 0)
        self.assertEqual(wet["safety_trim_db"], mix["safety_trim_db"])
        gain = 10 ** (mix["safety_trim_db"] / 20)
        x = pcm(self.src)[1][:, 0].astype(float)
        h = pcm(self.ir)[1].astype(float)
        expected = np.stack([np.convolve(x, c) for c in h.T], axis=1)
        expected *= gain * np.sqrt(2 * (x * x).sum() / (expected**2).sum())
        np.testing.assert_allclose(pcm(self.root / "wet.wav")[1], expected, atol=4e-7)
        expected[: len(x)] += x[:, None] * gain
        np.testing.assert_allclose(pcm(self.dst)[1], expected, atol=4e-7)
        self.assertEqual(mix["tail_frames"], 2)
        self.assertEqual(original, self.src.read_bytes())

    def test_stereo_no_crosstalk(self):
        wavfile.write(self.ir, 16000, np.array([8000, 2000], np.int16))
        wavfile.write(self.src, 16000, np.array([[1000, 0], [500, 0]], np.int16))
        render("s.wav", "out.wav", impulse="i.wav", predelay_ms=10, wet_only=True)
        y = pcm(self.dst)[1]
        self.assertFalse(y[:160].any())
        self.assertFalse(y[:, 1].any())
        self.assertGreater(y[160, 0], 0)

    def test_rejections(self):
        for args in (
            {"decay_s": float("nan")},
            {"predelay_ms": -1},
            {"return_db": 2},
            {"impulse": "s.wav"},
            {"impulse": "../outside.wav"},
        ):
            with self.assertRaises(ValueError):
                render("s.wav", "out.wav", **args)
        for rate, frames in ((8000, 2), (16000, 2), (16000, 128001)):
            wavfile.write(self.ir, rate, np.zeros(frames, np.int16))
            with self.assertRaises(ValueError):
                render("s.wav", "out.wav", impulse="i.wav")
        self.assertFalse(self.dst.exists())
        with self.assertRaises(ValueError):
            render("s.wav", "s.wav")

    def test_source_changed(self):
        with (
            patch.object(room, "digest", side_effect=["before", "after"]),
            self.assertRaisesRegex(ValueError, "verification"),
        ):
            render("s.wav", "out.wav")
        self.assertFalse(self.dst.exists())

    async def test_stdio(self):
        server = StdioServerParameters(
            command=sys.executable,
            args=[str(Path(room.__file__).with_name("studio.py"))],
            env=dict(os.environ),
        )
        async with stdio_client(server) as streams, ClientSession(*streams) as client:
            await client.initialize()
            res = await client.call_tool(
                "convolution_reverb",
                {"source": "s.wav", "destination": "out.wav", "wet_only": True},
            )
            self.assertFalse(res.isError, res.content)
        second = render("s.wav", "repeat.wav", wet_only=True)
        self.assertEqual(second["sha256"], room.digest(self.dst))
        y = pcm(self.dst)[1]
        self.assertEqual(y.shape, (68000 + 19200 - 1 + 288, 2))
        self.assertFalse(y[:288].any())
        self.assertGreater(np.std(y[-1000:]), 0)
        self.assertLess(abs(np.corrcoef(y.T)[0, 1]), 0.3)
