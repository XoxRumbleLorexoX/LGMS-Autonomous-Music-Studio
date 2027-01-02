"""End-to-end arrangement check over MCP, without GarageBand or user audio."""

import json
import os
import shutil
import struct
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from engineering import loudness
from test_accompaniment import chords, notes
from test_editable import prepared
from test_timing_copy import timing_fixture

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

            template = root / "Prepared.band" / relative
            template.parent.mkdir(parents=True)
            template.write_bytes(prepared())
            args = {"project": "Prepared.band", "region": 1, "parts": ["Bass", "Drums"]}
            probe = await invoke("arrangement_preflight", **args)
            self.assertTrue(probe["offline_compatible"])
            self.assertFalse((root / "LGMS-Sessions").exists())
            changed = await invoke("arrangement_copy", **args)
            proof = await invoke("verify_arrangement_copy", working=changed["working"])
            self.assertEqual(proof["slots"], probe["slots"])
            self.assertTrue(proof["reproduced_from_backup"])
            self.assertFalse(proof["garageband_verified"])
            self.assertEqual(template.read_bytes(), prepared())
            session = await invoke("snapshot", project="Chords.band")
            tools = await client.list_tools()
            self.assertIn("region_timing_review", {t.name for t in tools.tools})
            timing = await invoke("region_timing_review", working=session["working"],
                                  region=1, grid="triplet")
            self.assertEqual(timing["status"], "insufficient repeated timing")
            self.assertEqual(timing["grid"], "triplet")
            unchanged = await invoke("region_timing_alternative",
                                     working=session["working"], region=1)
            self.assertEqual(unchanged["status"], "no eligible moves")
            self.assertNotIn("folder", unchanged)
            take = root / "Take.band" / relative
            take.parent.mkdir(parents=True)
            phrase = chords([notes([60], 960 * i + (91 if i == 9 else 11), 401)[0]
                             for i in range(16)])
            struct.pack_into("<I", phrase, len(phrase) - (16 * 32 + 16) - 40, 15360)
            take.write_bytes(phrase)
            copy = await invoke("snapshot", project="Take.band")
            pair = await invoke("region_timing_alternative", working=copy["working"], region=1)
            self.assertEqual(pair["moves"][0]["to_tick"], 960 * 9 + 51)
            self.assertFalse(pair["imported"])
            folder = Path(pair["folder"])
            self.assertEqual(json.loads((folder / "Timing.json").read_text()), pair)
            self.assertNotEqual((folder / "Original.mid").read_bytes(),
                                (folder / "Alternative.mid").read_bytes())
            self.assertEqual(take.read_bytes(), phrase)
            self.assertFalse((await invoke("verify_session", working=copy["working"]))["changed"])
            editable = root / "Timing.band" / relative
            editable.parent.mkdir(parents=True)
            raw, _ = timing_fixture()
            editable.write_bytes(raw)
            edited = await invoke("region_timing_copy", project="Timing.band", region=1)
            checked = await invoke("verify_timing_copy", working=edited["working"])
            self.assertTrue(checked["reproduced_from_backup"])
            self.assertEqual(checked["moves"], pair["moves"])
            self.assertFalse(checked["garageband_verified"])
            self.assertEqual(editable.read_bytes(), raw)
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
