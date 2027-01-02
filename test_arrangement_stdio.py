"""End-to-end arrangement check over MCP, without GarageBand or user audio."""

import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from engineering import loudness
from test_accompaniment import chords

ROOT = Path(__file__).resolve().parent


@unittest.skipUnless(
    all(shutil.which(t) for t in ("node", "ffprobe", "ffmpeg")),
    "Local media tools required",
)
class ArrangementTransport(unittest.IsolatedAsyncioTestCase):
    async def test_pair(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        env = {
            "HOME": str(root),
            "LGMS_AUDIO_ROOT": str(root),
            "PATH": os.environ["PATH"],
        }
        relative = Path("Alternatives/000/ProjectData")
        source = root / "Chords.band" / relative
        source.parent.mkdir(parents=True)
        source.write_bytes(chords())
        server = StdioServerParameters(
            command=sys.executable, args=[str(ROOT / "studio.py")], env=env
        )
        async with stdio_client(server) as streams, ClientSession(*streams) as client:
            await client.initialize()

            async def invoke(name, **kwargs):
                result = await client.call_tool(name, kwargs)
                self.assertFalse(result.isError, result.content)
                return result.structuredContent or json.loads(result.content[0].text)

            session = await invoke("snapshot", project="Chords.band")
            sketch = await invoke(
                "region_arrangement",
                working=session["working"],
                region=1,
                key="C major",
                feel="compare",
            )
            trial = sketch["preview"]["trial"]
            self.assertNotIn("mapping", trial)
            self.assertNotEqual(
                Path(sketch["output"]).read_bytes(),
                Path(sketch["alternative"]).read_bytes(),
            )
            self.assertEqual((await invoke("arrangement_preferences"))["trial_ids"], [])
            self.assertFalse(
                (await invoke("verify_session", working=session["working"]))["changed"]
            )
        with patch.dict(os.environ, env):
            folder = Path(trial["player"]).parent
            levels = [
                loudness(str(folder / name))["lufs"] for name in ("A.wav", "B.wav")
            ]
        self.assertLessEqual(abs(levels[0] - levels[1]), 0.2)
        self.assertEqual(source.read_bytes(), chords())
        for name in ("working", "backup"):
            self.assertEqual((Path(session[name]) / relative).read_bytes(), chords())
