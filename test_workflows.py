import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import studio


class Workflows(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        env = patch.dict(os.environ, LGMS_AUDIO_ROOT=str(self.root))
        env.start()
        self.addCleanup(env.stop)
        self.sections = [dict(name="A", bars=1, repeat=2), dict(name="B", bars=1)]
        self.parts = [dict(name="Test", clips={"A":[dict(start=0, duration=1, pitch=60)]}),
                      dict(name="Layer", clips={"B":[dict(start=1, duration=1, pitches=[60,64,67])]})]

    async def asyncTearDown(self):
        await studio.shutdown()

    async def test_arrangement(self):
        timeline = studio.plan_sections(self.sections, "6/8", 120)
        self.assertEqual(timeline[-1]["end_seconds"],4.5)
        output = await studio.arrange_score(self.sections, self.parts, "clip.mid", "D minor", "6/8")
        data = output["metadata"]
        self.assertEqual(data["key_signature"]["fifths"], -1)
        self.assertEqual(data["time_signature"]["beat_type"],8)
        self.assertEqual([m["tick"] for m in data["markers"]], [0,1440,2880])
        self.assertEqual(data["note_on_count"],5)
        self.assertEqual(data["tracks"],3)

    async def test_invalid(self):
        self.parts[0]["clips"]["A"][0]["duration"] = 5
        with self.assertRaises(ValueError):
            await studio.arrange_score(self.sections, self.parts, "clip.mid","C major")
        self.assertFalse((self.root/"clip.mid").exists())

    @unittest.skipUnless(__import__("shutil").which("node"), "Node unavailable")
    def test_project_reader(self):
        import struct

        def record(tag, payload, group=0):
            header = bytearray(36)
            header[:4] = tag[::-1]
            struct.pack_into("<I", header,8,group)
            struct.pack_into("<I", header,28,len(payload))
            return header+payload

        song = bytearray(0x440)
        struct.pack_into("<I",song,0x180,38400+3840)
        tempo = bytearray(32)
        tempo[0] = 0x60
        struct.pack_into("<I",tempo,16,1100000)
        track = struct.pack("<III",1,0,2)
        strip = bytearray(0xb0)
        strip[0x60] = 128
        strip[0x9e] = 4
        strip[0xa0:0xa4] = b"Test"
        records = (record(b"Song",song)+record(b"EvSq",tempo)+
                   record(b"Trak",track,0x40000)+record(b"Envi",strip,0x20000))
        binary = bytearray(24)
        binary[:4] = bytes.fromhex("2347c0ab")
        struct.pack_into("<I",binary,16,len(records))
        for name in ("Test.band","Test.logicx"):
            data = self.root/name/"Alternatives/000/ProjectData"
            data.parent.mkdir(parents=True)
            data.write_bytes(binary + records)
            stat = studio.inspect_project(name)
            self.assertEqual(stat["tempo"],110)
            self.assertEqual(stat["bars_4_4_equivalent"],1)
            self.assertEqual(stat["tracks"][0]["kind"],"instrument")
            self.assertNotIn("name",stat["tracks"][0])
            self.assertEqual(studio.inspect_project(name,True)["tracks"][0]["name"],"Test")
            self.assertEqual(data.read_bytes(),binary + records)
            data.write_bytes(b"invalid")
            with self.assertRaises(ValueError):
                studio.inspect_project(name)

    def test_inventory(self):
        audio = self.root/"Library/Audio"
        (audio/"Plug-Ins/Components/LGMSExample.component").mkdir(parents=True)
        (audio/"Presets/Vendor").mkdir(parents=True)
        (audio/"Presets/Vendor/LGMSExample.aupreset").touch()
        with patch.object(Path,"home",return_value=self.root):
            self.assertEqual([i["kind"] for i in studio.sound_inventory("LGMSExample")["items"]],
                             ["unit","preset"])
            self.assertTrue(studio.sound_inventory("LGMSExample",1)["truncated"])

    def test_version(self):
        original = self.root/"Demo.band"
        original.mkdir()
        (original/"Data").write_bytes(b"first")
        self.assertIn(str(original),studio.list_projects())
        work = studio.snapshot(str(original))["working"]
        (Path(work)/"Data").write_bytes(b"second")
        version = Path(studio.save_version(work,"Take 2")["version"])
        self.assertEqual((version/"Data").read_bytes(),b"second")
        self.assertEqual((original/"Data").read_bytes(),b"first")
        with self.assertRaises(FileExistsError):
            studio.save_version(work,"Take 2")
        with self.assertRaises(ValueError):
            studio.save_version(work,"../outside")

    def test_reaper(self):
        project = self.root/"Test.rpp"
        project.write_text('<REAPER_PROJECT 0.1\n TEMPO 95 4 4\n <TRACK\n <ITEM\n >\n >\n>\n')
        self.assertEqual(studio.inspect_reaper("Test.rpp"),dict(tracks=1,items=1,bpm=95))
        project.write_text("<REAPER_PROJECT")
        with self.assertRaises(ValueError):
            studio.inspect_reaper("Test.rpp")

    async def test_close(self):
        original = self.root/"Example.band"
        original.mkdir()
        (original/"Data").write_bytes(b"test")
        work = studio.snapshot(str(original))["working"]
        with patch.object(studio,"providers",return_value={"visualfart":{"allowed_tools":["gb_close_project"]}}), \
             patch.object(studio,"front",side_effect=[Path(work),Path(work),None]), \
             patch.object(studio,"request",return_value={"isError":False}) as request:
            with self.assertRaises(ValueError):
                await studio.invoke_tool("visualfart","gb_close_project",{"discardChanges":True},work)
            request.assert_not_called()
            await studio.invoke_tool("visualfart","gb_close_project",{},work)
            request.assert_awaited_once_with("visualfart","gb_close_project",{"discardChanges":False})
