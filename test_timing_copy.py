import json
import os
import shutil
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from editable import DATA
from projects import fingerprint
from test_accompaniment import chords, notes
from test_editable import prepared, record
from timing_copy import region_timing_copy, verify_timing_copy


def timing_fixture(controller=False, shared=False):
    phrase = chords([notes([60], i * 960 + (91 if i == 9 else 11), 401)[0]
                     for i in range(16)])
    start = len(phrase) - (16 * 32 + 16)
    struct.pack_into("<I", phrase, start - 40, 15360)
    struct.pack_into("<I", phrase, 24 + 36 + 0x180, 38400 + 15360)
    # Preserve an opaque articulation byte in the moved note.
    phrase[start + 9 * 32 + 23] = 137
    if controller:
        phrase[-16:-16] = bytes([0xB0]) + bytes(15)
        struct.pack_into("<I", phrase, start - 8, 16 * 32 + 32)
    if shared:
        phrase += record(b"EvSq", bytes(48), 65536)
    phrase += prepared()[len(chords()):]
    struct.pack_into("<I", phrase, 16, len(phrase) - 24)
    return phrase, start + 9 * 32 + 4


@unittest.skipUnless(shutil.which("node"), "Needs Node")
class TimingCopy(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.dict(os.environ, HOME=str(self.root), LGMS_AUDIO_ROOT=str(self.root)))
        self.source = self.root / "Source.band"
        (self.source / DATA).parent.mkdir(parents=True)
        (self.source / "Other").write_bytes(b"unchanged")
        self.raw, self.offset = timing_fixture()
        (self.source / DATA).write_bytes(self.raw)

    def test_only_tick_changes(self):
        before = fingerprint(self.source)
        result = region_timing_copy("Source.band", 1)
        work = Path(result["working"])
        expected = bytearray(self.raw)
        struct.pack_into("<I", expected, self.offset, 38400 + 960 * 9 + 51)
        self.assertEqual((work / DATA).read_bytes(), expected)
        self.assertEqual(fingerprint(self.source), before)
        self.assertEqual(fingerprint(Path(result["backup"])), before)
        self.assertEqual((work / "Other").read_bytes(), b"unchanged")
        proof = verify_timing_copy(str(work))
        self.assertTrue(proof["reproduced_from_backup"])
        self.assertFalse(proof["garageband_verified"])
        report = Path(result["report"])
        saved = report.read_bytes()
        data = json.loads(saved)
        data["moves"][0]["to_tick"] += 1
        report.write_text(json.dumps(data))
        with self.assertRaisesRegex(ValueError, "report"):
            verify_timing_copy(str(work))
        report.write_bytes(saved)
        (work / "Other").write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "package"):
            verify_timing_copy(str(work))
        (Path(result["backup"]) / "Other").write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "backup"):
            verify_timing_copy(str(work))

    def test_no_write_when_unsupported(self):
        for raw in (prepared(), timing_fixture(controller=True)[0],
                    timing_fixture(shared=True)[0]):
            (self.source / DATA).write_bytes(raw)
            with self.assertRaises(ValueError):
                region_timing_copy("Source.band", 1)
            self.assertEqual((self.source / DATA).read_bytes(), raw)
        self.assertFalse((self.root / "LGMS-Sessions").exists())

    def test_drift_before_snapshot(self):
        with patch("timing_copy.fingerprint", side_effect=["old", "new"]):
            with self.assertRaisesRegex(ValueError, "changed during preflight"):
                region_timing_copy("Source.band", 1)
        self.assertFalse((self.root / "LGMS-Sessions").exists())
