import os
import shutil
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import studio
from session_music import _harmonize


def fixture(pitch=60):
    def record(tag, payload, group=0):
        header = bytearray(36)
        header[:4] = tag[::-1]
        struct.pack_into("<I", header, 8, group)
        struct.pack_into("<I", header, 28, len(payload))
        return header + payload

    song = bytearray(0x440)
    struct.pack_into("<I", song, 0x180, 42240)
    tempo = bytearray(32)
    tempo[0] = 0x60
    struct.pack_into("<I", tempo, 16, 1100000)
    records = record(b"Song", song) + record(b"EvSq", tempo)
    if pitch is not None:
        region = bytearray(82)
        struct.pack_into("<I", region, 78, 3840)
        event = bytearray(48)
        event[0], event[11], event[12] = 0x90, 100, pitch
        struct.pack_into("<I", event, 4, 38400)
        struct.pack_into("<I", event, 28, 960)
        records += record(b"MSeq", region, 65536) + record(b"EvSq", event, 65536)
    binary = bytearray(24)
    binary[:4] = bytes.fromhex("2347c0ab")
    struct.pack_into("<I", binary, 16, len(records))
    return binary + records


class Layers(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        env = patch.dict(os.environ, LGMS_AUDIO_ROOT=str(self.root))
        env.start()
        self.addCleanup(env.stop)
        self.data = Path("Alternatives/000/ProjectData")
        self.original = self.root/"Template.band"/self.data
        self.original.parent.mkdir(parents=True)
        self.original.write_bytes(fixture(None))

    async def asyncTearDown(self):
        await studio.shutdown()

    @unittest.skipUnless(shutil.which("node"), "Node required")
    async def test_saved_layer(self):
        session = studio.new_from_template("Template.band")
        work = session["working"]
        (Path(work)/self.data).write_bytes(fixture())
        self.assertEqual(studio.compare_session(work)["saved_before_after"],
                         {"midi_regions":[0,1], "midi_notes":[0,1]})
        self.assertEqual(studio.inspect_project(work)["regions"][0]["index"], 1)
        result = await studio.region_harmony(work, 1, 0, "major")
        self.assertFalse(result["imported"])
        self.assertIn(bytes([0x90,64,80]), Path(result["output"]).read_bytes())
        self.assertEqual(self.original.read_bytes(), fixture(None))
        self.assertEqual((Path(session["backup"])/self.data).read_bytes(), fixture(None))
        self.assertEqual((Path(work)/self.data).read_bytes(), fixture())
        with self.assertRaises(ValueError):
            await studio.region_harmony(work, 2, 0, "major")
        self.original.write_bytes(b"changed")
        with self.assertRaises(ValueError):
            await studio.region_harmony(work, 1, 0, "major")
        self.assertEqual(len(list(Path(work).parent.glob("*.mid"))), 1)

    def test_intervals(self):
        note = dict(tick=960, pitch=60, velocity=80, channel=0, length=480)
        layer = _harmonize([note], 0, "minor", -2)[0]
        self.assertEqual((layer["pitch"],layer["start"],layer["duration"]), (56,480,240))
        for notes in ([note,note], [dict(note,pitch=61)], [dict(note,channel=9)]):
            with self.assertRaises(ValueError):
                _harmonize(notes, 0, "major", 2)
