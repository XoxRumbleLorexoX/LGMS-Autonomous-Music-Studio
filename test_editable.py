import json
import os
import shutil
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import studio
from editable import DATA, arrangement_copy
from inspection import _read_saved
from projects import fingerprint, verify_session
from test_accompaniment import broken, chords


def record(tag, payload, group):
    header = bytearray(36)
    header[:4] = tag[::-1]
    struct.pack_into("<I", header, 8, group)
    struct.pack_into("<I", header, 28, len(payload))
    return header + payload


def prepared(
    *,
    arpeggio=False,
    occupied=False,
    no_program=False,
    duplicate=False,
    misaligned=False,
    controller=False,
    shared=False,
    audio=False,
):
    project = bytearray(chords(broken() if arpeggio else None))
    positions = bytearray()
    for track, name in enumerate(("Source", "Bass", "Pluck", "Drums"), 1):
        strip = track + 20
        project += record(b"Trak", struct.pack("<III", 0x140001, 0, strip), 0x40000)
        envi = bytearray(160)
        envi[96] = 0 if audio and track == 2 else 128
        project += record(b"Envi", envi, strip << 16)
        placement = bytearray(80)
        placement[0] = 0x20
        struct.pack_into("<Q", placement, 4, 34560 + int(misaligned and track == 2))
        struct.pack_into("<I", placement, 16, strip)
        placement[20] = track
        link = 1 if track == 1 else track + 4
        struct.pack_into("<I", placement, 32, link)
        positions += placement
        if track == 1:
            continue
        title = ("LGMS " + ("Bass" if duplicate else name)).encode()
        mseq = bytearray(18 + len(title) + (len(title) % 2) + 64)
        struct.pack_into("<H", mseq, 16, len(title))
        mseq[18 : 18 + len(title)] = title
        struct.pack_into("<I", mseq, len(mseq) - 4, 3840)
        project += record(b"MSeq", mseq, link << 16)
        channel = 9 if track == 4 else track - 1
        events = bytearray(16)
        events[0] = 0xC0 + channel
        events[11] = 33
        struct.pack_into("<I", events, 4, 38400)
        if track == 2:
            note = bytearray(32)
            note[0] = 0x90 + channel
            note[11] = 100 if occupied else 1
            note[12] = 60
            struct.pack_into("<I", note, 4, 38400)
            struct.pack_into("<I", note, 28, 480)
            if no_program:
                events.clear()
            events += note
            if controller:
                events += bytes([0xB0 + channel]) + bytes(15)
        events += bytes(16)
        project += record(b"EvSq", events, link << 16)
        if shared and track == 2:
            project += record(b"EvSq", events, link << 16)
    project += record(b"EvSq", positions + bytes(16), 0x40000)
    struct.pack_into("<I", project, 16, len(project) - 24)
    return project


@unittest.skipUnless(shutil.which("node"), "Node required")
class Editable(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(
            patch.dict(os.environ, HOME=str(self.root), LGMS_AUDIO_ROOT=str(self.root))
        )
        self.source = self.root / "Source.band"
        (self.source / DATA).parent.mkdir(parents=True)
        (self.source / DATA).write_bytes(prepared())
        (self.source / "Other").write_bytes(b"unrelated media")

    def test_arpeggio_slot_readback(self):
        (self.source / DATA).write_bytes(prepared(arpeggio=True))
        before = fingerprint(self.source)
        args = (str(self.source), 1, ["Bass", "Pluck", "Drums"])
        with self.assertRaises(ValueError):
            studio.arrangement_preflight(*args)
        preview = studio.arrangement_preflight(*args, allow_arpeggios=True)
        result = arrangement_copy(*args, allow_arpeggios=True)
        self.assertEqual(preview["arpeggios"], result["arpeggios"])
        self.assertEqual(result["arpeggios"][0]["chord"], "C major")
        self.assertEqual(before, fingerprint(self.source))
        self.assertEqual(before, fingerprint(Path(result["backup"])))
        work = result["working"]
        self.assertTrue(studio.verify_arrangement_copy(work)["reproduced_from_backup"])
        report = Path(result["report"])
        record = json.loads(report.read_text())
        record["arpeggios"][0]["chord"] = "changed"
        report.write_text(json.dumps(record))
        with self.assertRaisesRegex(ValueError, "Cannot reproduce"):
            studio.verify_arrangement_copy(work)

    def test_swing_slots(self):
        before = fingerprint(self.source)
        args = (str(self.source), 1, ["Bass", "Pluck", "Drums"], "swing")
        preflight = studio.arrangement_preflight(*args)
        result = arrangement_copy(*args)
        self.assertEqual(result["slots"], preflight["slots"])
        self.assertEqual(result["feel"], "swing")
        work = result["working"]
        bass = _read_saved(work, False, 2)["notes"]
        self.assertEqual([n["tick"] for n in bass], [0, 1600, 1920])
        kit = _read_saved(work, False, 4)["notes"]
        self.assertEqual([n["tick"] for n in kit if n["pitch"] == 42][:2], [0, 640])
        self.assertTrue(studio.verify_arrangement_copy(work)["reproduced_from_backup"])
        self.assertEqual(fingerprint(self.source), before)
        self.assertEqual(fingerprint(Path(result["backup"])), before)

    def test_all(self):
        before = fingerprint(self.source)
        result = arrangement_copy(
            str(self.source), 1, ["Bass", "Pluck", "Drums"], "driving"
        )
        self.assertEqual(fingerprint(self.source), before)
        self.assertEqual(fingerprint(Path(result["backup"])), before)
        work = Path(result["working"])
        self.assertTrue(verify_session(str(work))["changed"])
        self.assertEqual((work / "Other").read_bytes(), b"unrelated media")
        self.assertEqual(result["working_sha256"], fingerprint(work))
        self.assertTrue(result["offline_verified"])
        self.assertFalse(result["garageband_verified"])
        self.assertFalse(result["release_approved"])
        self.assertEqual(
            json.loads(Path(result["report"]).read_text())["slots"], result["slots"]
        )
        self.assertEqual([s["track"] for s in result["slots"]], [2, 3, 4])
        self.assertEqual(
            _read_saved(str(work), False, 2)["notes"][0],
            {"channel": 1, "pitch": 40, "velocity": 75, "tick": 0, "length": 600},
        )
        self.assertEqual(_read_saved(str(work), False, 4)["notes"][0]["channel"], 9)
        self.assertEqual(
            _read_saved(str(work), False, 1), _read_saved(str(self.source), False, 1)
        )
        self.assertEqual(
            studio.inspect_project(str(work))["midi_notes"],
            6 + sum(s["count"] for s in result["slots"]),
        )

    def test_no_added_program(self):
        (self.source / DATA).write_bytes(prepared(no_program=True))
        result = arrangement_copy(str(self.source), 1, ["Bass"])
        raw = (Path(result["working"]) / DATA).read_bytes()
        pos = 24
        while pos < len(raw):
            length = struct.unpack_from("<I", raw, pos + 28)[0]
            if (
                raw[pos : pos + 4] == b"qSvE"
                and struct.unpack_from("<I", raw, pos + 8)[0] == 6 << 16
            ):
                self.assertEqual(raw[pos + 36], 0x91)
                return
            pos += 36 + length
        self.fail("Missing bass note list")

    def test_preflight(self):
        state = studio.arrangement_preflight(
            str(self.source), 1, ["Bass", "Pluck", "Drums"]
        )
        self.assertTrue(state["offline_compatible"])
        self.assertFalse(state["garageband_verified"])
        self.assertEqual(len(state["slots"]), 3)
        self.assertEqual((self.source / DATA).read_bytes(), prepared())
        self.assertFalse((self.root / "LGMS-Sessions").exists())

    def test_drift_and_evidence(self):
        result = arrangement_copy(str(self.source), 1, ["Bass"])
        work = Path(result["working"])
        report = Path(result["report"])
        plan = json.loads(report.read_text())
        plan["slots"][0]["track"] = 99
        report.write_text(json.dumps(plan))
        with self.assertRaisesRegex(ValueError, "reproduce"):
            studio.verify_arrangement_copy(str(work))
        (work / "Other").write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "changed"):
            studio.verify_arrangement_copy(str(work))

    def test_subset(self):
        result = arrangement_copy(str(self.source), 1, ["Drums"])
        self.assertEqual(len(result["slots"]), 1)
        self.assertEqual(
            _read_saved(result["working"], False, 2),
            _read_saved(str(self.source), False, 2),
        )

    def test_unsafe_slots(self):
        for key, message in (
            ("occupied", "marker"),
            ("controller", "marker"),
            ("shared", "ambiguous"),
            ("duplicate", "exactly one"),
            ("misaligned", "Align"),
            ("audio", "instrument"),
        ):
            with self.subTest(key=key):
                source = prepared(**{key: True})
                (self.source / DATA).write_bytes(source)
                with self.assertRaisesRegex(ValueError, message):
                    arrangement_copy(str(self.source), 1, ["Bass"])
                self.assertEqual((self.source / DATA).read_bytes(), source)
        self.assertFalse(list(self.root.rglob("ArrangementCopy.json")))

    def test_changed_during_write(self):
        import editable

        render = editable._render

        def change(work, *args):
            output = render(work, *args)
            (work / "Other").write_bytes(b"changed")
            return output

        with (
            patch.object(editable, "_render", side_effect=change),
            self.assertRaisesRegex(ValueError, "changed"),
        ):
            arrangement_copy(str(self.source), 1, ["Bass"])
        self.assertEqual((self.source / DATA).read_bytes(), prepared())
        self.assertFalse(list(self.root.rglob("ArrangementCopy.json")))
