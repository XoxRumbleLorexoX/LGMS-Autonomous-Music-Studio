import copy
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from composition import render
from timing_alternative import _plan, _verify, region_timing_alternative


def phrase():
    return dict(tempo=120, length=16 * 960, notes=[
        dict(tick=i * 960 + (100 if i == 6 else 20), length=401,
             pitch=pitch, velocity=83, channel=3)
        for i in range(16) for pitch in (60, 64, 67)
    ])


class TimingAlternative(unittest.TestCase):
    def test_keep_chords_and_groove(self):
        data = phrase()
        before = copy.deepcopy(data)
        for strength in (25, 50, 100):
            notes, report = _plan(data, "sixteenth", strength)
            expected = copy.deepcopy(data["notes"])
            for n in expected[18:21]:
                n["tick"] -= round(80 * strength / 100)
            self.assertEqual(notes, expected)
            self.assertEqual(report["moves"][0]["notes"], 3)
            self.assertEqual(report["after"]["flagged"], int(strength == 25))
        self.assertEqual(before, data)

    def test_hold(self):
        data = phrase()
        data["notes"][15]["length"] = 990
        notes, report = _plan(data, "sixteenth", 100)
        self.assertEqual(notes, data["notes"])
        self.assertIn("adjacent", report["held"][0]["reason"])
        data = phrase()
        data["notes"] = data["notes"][:27]
        self.assertFalse(_plan(data, "triplet", 100)[1]["moves"])
        data = phrase()
        for n in data["notes"][:3]:
            n["tick"] = 12
        for n in data["notes"][18:21]:
            n["tick"] = 20 + 960 * 6
        for n in data["notes"][45:]:
            n.update(tick=15 * 960 - 65, length=1025)
        self.assertIn("boundary", _plan(data, "sixteenth", 100)[1]["held"][0]["reason"])

    def test_reject(self):
        for value in (0, 101, True, 2.5):
            with self.assertRaises(ValueError):
                _plan(phrase(), "sixteenth", value)
        for changed in (dict(length=1100), dict(channel=0)):
            data = phrase()
            data["notes"][0].update(changed)
            with self.assertRaises(ValueError):
                _plan(data, "sixteenth", 50)

    def test_midi_integrity(self):
        path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "test.mid"
        notes = phrase()["notes"]
        render([dict(n, start=n["tick"], duration=n["length"]) for n in notes],
               path, 120, ppq=960, end_tick=15360)
        _verify(path, notes, 120, 15360)
        original = path.read_bytes()
        for index in (13, 28, 34, -4, -1):
            damaged = bytearray(original)
            damaged[index] ^= 1
            path.write_bytes(damaged)
            with self.assertRaises(ValueError):
                _verify(path, notes, 120, 15360)

    def test_interrupted(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        with patch("timing_alternative.local", return_value=root / "Edit.band"), \
             patch("timing_alternative._read_saved", return_value=phrase()), \
             patch("timing_alternative.session_identity", side_effect=[{}, {"changed": True}]):
            with self.assertRaisesRegex(ValueError, "Session changed"):
                region_timing_alternative("Edit.band", 1)
        self.assertEqual(list(root.iterdir()), [])
