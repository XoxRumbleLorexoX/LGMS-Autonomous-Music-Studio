import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from scipy.io import wavfile

import listening
import room
from engineering import pcm


@unittest.skipUnless(
    shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg required"
)
class Trial(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(
            patch.dict(os.environ, HOME=str(self.root), LGMS_AUDIO_ROOT=str(self.root))
        )
        rng = np.random.default_rng(55)
        for name, shape in (("Lead", 48000), ("Bed", (48000, 2))):
            wavfile.write(
                self.root / (name + ".wav"),
                24000,
                rng.integers(-10000, 10000, shape, dtype=np.int16),
            )

    def test_full_mix(self):
        with patch("listening.secrets.randbelow", return_value=1):
            trial = room.room_comparison("Lead.wav", "Bed.wav")
        pending = listening.listening_history()[0]
        self.assertIsNone(pending["choice"])
        self.assertNotIn("room_render", pending)
        self.assertNotIn("Lead", json.dumps(trial))
        answer = listening.blind_choice(trial["trial"], "A", "synthetic fixture")
        self.assertFalse(answer["release_approved"])
        self.assertEqual(answer["room_choice"], "room")
        levels = answer["matched_levels"]
        self.assertLessEqual(abs(levels["A"]["lufs"] - levels["B"]["lufs"]), 0.2)
        render = answer["room_render"]
        dry = pcm(Path(render["dry_mix"]))[1]
        wet = pcm(Path(render["room_mix"]))[1]
        fx = pcm(Path(render["output"]))[1]
        gain = 10 ** (render["bus_trim_db"] / 20)
        expected = (
            (pcm(self.root / "Lead.wav")[1] + pcm(self.root / "Bed.wav")[1])
            * gain
            * 10 ** (render["safety_trim_db"] / 20)
        )
        np.testing.assert_allclose(dry[:48000], expected, atol=2e-7)
        np.testing.assert_allclose(wet - dry, fx * gain, atol=2e-7)
        self.assertFalse(dry[48000:].any())
        self.assertTrue(wet[48000:].any())
        with self.assertRaises(ValueError):
            listening.blind_choice(trial["trial"], "B")

    async def test_mcp_and_tampering(self):
        server = StdioServerParameters(
            command=sys.executable,
            args=[str(Path(room.__file__).with_name("studio.py"))],
            env=dict(os.environ),
        )
        async with stdio_client(server) as streams, ClientSession(*streams) as client:
            await client.initialize()
            prepared = await client.call_tool(
                "prepare_room_session", {"source": "Lead.wav"}
            )
            self.assertFalse(prepared.isError, prepared.content)
            dry = prepared.structuredContent or json.loads(prepared.content[0].text)
            self.assertEqual(dry["selected"], "dry")
            self.assertNotIn("production", dry)
            policy = await client.call_tool("room_preferences", {})
            self.assertFalse(policy.isError, policy.content)
            summary = policy.structuredContent or json.loads(policy.content[0].text)
            self.assertIsNone(summary["recommendation"])
            result = await client.call_tool("room_comparison", {"source": "Lead.wav"})
            self.assertFalse(result.isError, result.content)
            trial = result.structuredContent or json.loads(result.content[0].text)
        self.assertTrue(Path(trial["player"]).is_file())
        fx = next(self.root.glob("LGMS-Room-*/Return.wav"))
        saved = fx.read_bytes()
        fx.write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "Room input"):
            listening.blind_choice(trial["trial"], "A")
        fx.write_bytes(saved)
        (self.root / "Lead.wav").write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "Room input"):
            listening.blind_choice(trial["trial"], "B")
        self.assertIsNone(listening.listening_history()[0]["choice"])

    def test_wrong_geometry(self):
        wavfile.write(self.root / "Bad.wav", 24000, np.zeros(46000, np.int16))
        with self.assertRaisesRegex(ValueError, "Align"):
            room.room_comparison("Lead.wav", "Bad.wav")
        self.assertFalse(list(self.root.glob("LGMS-Room-*")))
        self.assertEqual(listening.listening_history(), [])
