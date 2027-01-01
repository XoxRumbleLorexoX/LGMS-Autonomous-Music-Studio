import json
import os
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

import studio


class MixLoop(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        env = patch.dict(os.environ, LGMS_AUDIO_ROOT=str(self.root))
        env.start()
        self.addCleanup(env.stop)

    def source(self):
        data = bytes(range(240))*1600
        with wave.open(str(self.root/"source.wav"), "wb") as stream:
            stream.setparams((2, 3, 16000, 0, "NONE", "PCM"))
            stream.writeframes(data)
        return data

    def test_loop(self):
        data = self.source()
        result = studio.export_loop("source.wav","out.wav",120,1,2,3)
        self.assertEqual(result["frames"],48000)
        with wave.open(result["output"], "rb") as stream:
            self.assertEqual(stream.readframes(48000), data[48000:144000]*3)
        with self.assertRaises(ValueError):
            studio.export_loop("source.wav","out.wav",120,0,1)

    def test_drift(self):
        self.source()
        result = studio.export_loop("source.wav","many.wav",131,0,1,81)
        self.assertEqual(result["frames"],round(16000*60*81/131))

    def test_bad_loop(self):
        self.source()
        for start, beats in ((-1,2),(0,0),(7,2)):
            with self.assertRaises(ValueError):
                studio.export_loop("source.wav","bad.wav",120,start,beats)
        with patch("loops.digest", side_effect=["a","b"]), self.assertRaises(RuntimeError):
            studio.export_loop("source.wav","bad.wav",120,0,1)
        self.assertFalse((self.root/"bad.wav").exists())

    async def mix(self, values, replies, switch=False):
        original = self.root/"Test.band"
        original.mkdir(exist_ok=True)
        (original/"Data").write_bytes(b"original")
        work = Path(studio.snapshot(str(original))["working"])
        config = {"yuta":{"allowed_tools":["set_mix"]}}
        with patch.object(studio,"providers",return_value=config), \
             patch.object(studio,"front",side_effect=[work,original if switch else work,work,work]), \
             patch.object(studio,"request",side_effect=replies) as send:
            self.send = send
            return await studio.invoke_tool("yuta","set_mix",{"tracks":values},str(work))

    def rows(self, volume=120, pan=64, name="A"):
        rows = [dict(track=1,name=name,volume=volume,pan=64),dict(track=2,name="B",volume=125,pan=pan)]
        return {"content":[{"type":"text","text":json.dumps(rows)}]}

    async def test_readback(self):
        changes = [dict(track=1,volume=111),dict(track=2,pan=65)]
        result = await self.mix(changes,[self.rows(),{},self.rows(111,65)])
        self.assertTrue(result["verified"])
        self.assertEqual([c.args[2]["tracks"] for c in self.send.await_args_list], [[],changes,[]])

    async def test_mismatch(self):
        for response in (self.rows(),self.rows(111,70),self.rows(111,name="C")):
            with self.assertRaisesRegex(RuntimeError,"mismatch"):
                await self.mix([dict(track=1,volume=111)],[self.rows(),{},response])

    async def test_guard(self):
        with self.assertRaises(RuntimeError):
            await self.mix([dict(track=1,volume=111)],[self.rows()],True)
        self.assertEqual(self.send.await_count,1)
        for entry in (dict(track=2,pan=200),dict(track=3,volume=20),dict(track=True,pan=12)):
            with self.assertRaises(ValueError):
                await self.mix([entry],[self.rows()])
            self.assertEqual(self.send.await_count,1)

    async def test_loop_stdio(self):
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client
        import desktop
        self.source()
        _, server = desktop.package(self.root)
        async with stdio_client(StdioServerParameters(**server)) as streams:
            async with ClientSession(*streams) as session:
                await session.initialize()
                result = await session.call_tool("export_loop", dict(
                    source="source.wav", destination="sample.wav", start_beat=1,
                    bpm=120, beats=2, repeats=2))
                self.assertFalse(result.isError, result)
                response = result.structuredContent or json.loads(result.content[0].text)
                self.assertEqual(response["frames"],32000)
                with wave.open(str(self.root/"sample.wav")) as output:
                    self.assertEqual(output.getnframes(),32000)
