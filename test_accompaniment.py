import json
import os
import shutil
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scipy.io import wavfile

import studio
from accompaniment import check_layers, harmony, parts_for, sketches
from listening import _pattern
from test_session_music import fixture


def notes(pitches, start=0, length=3840):
    return [
        {"tick": start, "length": length, "pitch": pitch, "channel": 0, "velocity": 90}
        for pitch in pitches
    ]


def chords():
    binary = bytearray(fixture()[:-48])
    events = bytearray()
    for note in notes([64, 67, 72], 0, 1920) + notes([57, 60, 64], 1920, 1920):
        event = bytearray(32)
        event[0], event[11], event[12] = 0x90, 90, note["pitch"]
        struct.pack_into("<I", event, 4, 38400 + note["tick"])
        struct.pack_into("<I", event, 28, note["length"])
        events += event
    events += bytes(16)
    struct.pack_into("<I", binary, len(binary) - 8, len(events))
    binary += events
    struct.pack_into("<I", binary, 16, len(binary) - 24)
    return binary


class Composer(unittest.TestCase):
    def test_chord_changes(self):
        data = {
            "length": 3840,
            "tempo": 100,
            "notes": notes([60, 64, 67], 0, 960)
            + notes([62, 65, 69, 72], 960, 960)
            + notes([62, 64], 1920, 960)
            + notes([60, 65, 69], 2880, 960),
        }
        chart = harmony(data)
        self.assertEqual(
            [n["chord"] for n in chart], ["C major", "D minor 7", None, "F major"]
        )
        self.assertEqual(chart[-1]["start_s"], 1.8)
        for feel in ("sparse", "driving", "swing"):
            parts = parts_for(chart, feel)
            for name, events in parts.items():
                for event in events:
                    i = int(event["start"])
                    self.assertNotEqual(i, 2)
                    self.assertLessEqual(event["start"] + event["duration"], i + 1)
                    if name != "Drums":
                        self.assertIn(event["pitch"] % 12, chart[i]["classes"])
        self.assertGreater(
            len(parts_for(chart, "driving")["Drums"]),
            len(parts_for(chart, "sparse")["Drums"]),
        )

    def test_swing_phrase_and_bass_approach(self):
        chart = harmony({
            "length": 16 * 960, "tempo": 98,
            "notes": notes([64, 67, 72], 0, 1920) + notes([57, 60, 64], 1920, 14 * 960)
        })
        layers = parts_for(chart, "swing")
        self.assertEqual(layers, parts_for(chart, "swing"))
        bass = layers["Bass"]
        self.assertEqual([n["pitch"] for n in bass[:3]], [40, 43, 45])
        self.assertEqual(round(bass[1]["start"] * 480), 800)
        hats = [n for n in layers["Drums"] if n["pitch"] == 42]
        self.assertEqual([round(n["start"] * 480) for n in hats[:4]], [0, 320, 480, 800])
        self.assertLess(hats[1]["velocity"], hats[0]["velocity"])
        fill = [n for n in layers["Drums"] if n["start"] >= 15 and n["pitch"] == 38]
        self.assertEqual([round((n["start"] - 15) * 480) for n in fill], [0, 160, 320])
        for events in layers.values():
            for event in events:
                self.assertLessEqual(event["start"] + event["duration"], 16)
                self.assertTrue(1 <= event["velocity"] <= 127)
        low = harmony({"length": 3840, "tempo": 120, "notes": notes([36, 64, 67])})
        self.assertNotIn("Bass", parts_for(low, "swing"))

    def test_preference_threshold(self):
        def row(index, choice):
            context = {
                "pair": ["sparse", "driving"],
                "style": "acoustic",
                "inputs": [str(index)],
                "expected": ["a", "b"],
            }
            return {
                "id": index,
                "choice": choice,
                "evidence": json.dumps(
                    {"sha": ["a", "b"], "order": [1, 0], "arrangement_trial": context}
                ),
            }

        rows = [row(1, "A"), row(1, "A"), row(2, "A")]
        self.assertIsNone(
            _pattern(rows, "acoustic", arrangement=True)["recommendation"]
        )
        rows.extend([row(3, "A"), row(4, "tie")])
        self.assertEqual(
            _pattern(rows, "acoustic", arrangement=True)["recommendation"], "driving"
        )
        self.assertIsNone(_pattern(rows, "other", arrangement=True)["recommendation"])
        self.assertIsNone(_pattern(rows, "acoustic")["recommendation"])

    def test_fast_preview(self):
        data = {"length": 3840, "tempo": 300, "notes": notes([60, 64, 67])}
        with tempfile.TemporaryDirectory() as tmp:
            sketches(Path(tmp), data, parts_for(harmony(data), "sparse"))
            for name in ("Guide.wav", "WithParts.wav"):
                rate, x = wavfile.read(Path(tmp) / name)
                self.assertEqual(len(x), rate)
                self.assertFalse(x[round(rate * 0.8) :].any())

    def test_no_extra_bass(self):
        chart = harmony({"length": 3840, "tempo": 120, "notes": notes([36, 64, 67])})
        self.assertNotIn("Bass", parts_for(chart, "sparse"))

    def test_refuse(self):
        for invalid in (
            {"length": 3839},
            {"tempo": 120.5},
            {"tempo_changes": True},
            {"notes": notes([60])},
            {"notes": notes([60, 64, 67, 71, 74])},
            {"notes": notes([60, 64, 67], 0, 100)},
            {"notes": [dict(n, channel=9) for n in notes([60, 64, 67])]},
        ):
            with self.assertRaises(ValueError):
                harmony(
                    {
                        "length": 3840,
                        "tempo": 120,
                        "notes": notes([60, 64, 67]),
                        **invalid,
                    }
                )


@unittest.skipUnless(shutil.which("node"), "Node required")
class Studio(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(
            patch.dict(os.environ, HOME=str(self.root), LGMS_AUDIO_ROOT=str(self.root))
        )
        self.data = Path("Alternatives/000/ProjectData")
        self.path = self.root / "Chords.band" / self.data
        self.path.parent.mkdir(parents=True)
        self.path.write_bytes(chords())
        self.session = studio.snapshot("Chords.band")
        self.work = self.session["working"]

    async def asyncTearDown(self):
        await studio.shutdown()

    @unittest.skipUnless(
        shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg required"
    )
    async def test_preview(self):
        result = await studio.region_arrangement(self.work, 1, "C major", "driving")
        self.assertFalse(result["imported"])
        self.assertEqual(result["parts"], ["Bass", "Pluck", "Drums"])
        evidence = json.loads(Path(result["evidence"]).read_text())
        self.assertEqual(
            [item["chord"] for item in evidence["chart"]],
            ["C major", "C major", "A minor", "A minor"],
        )
        midi = Path(result["output"])
        self.assertEqual(midi.read_bytes()[:4], b"MThd")
        self.assertEqual(result["notes"], sum(map(len, evidence["layers"].values())))
        guide, extra = [
            wavfile.read(midi.parent / f)[1] for f in ("Guide.wav", "WithParts.wav")
        ]
        self.assertEqual(len(guide), len(extra))
        self.assertFalse((guide == extra).all())
        trial = result["preview"]["trial"]
        self.assertTrue(Path(trial["player"]).is_file())
        self.assertEqual(trial["matched_within_lu"], 0.2)
        self.assertEqual(self.path.read_bytes(), chords())
        for key in ("backup", "working"):
            self.assertEqual(
                (Path(self.session[key]) / self.data).read_bytes(), chords()
            )

    @unittest.skipUnless(
        shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg required"
    )
    async def test_pair(self):
        studio.save_preference("style", "Fixture")
        with patch("listening.secrets.randbelow", return_value=1):
            result = await studio.region_arrangement(self.work, 1, "C major", "compare")
        trial = result["preview"]["trial"]["trial"]
        self.assertNotIn("mapping", studio.listening_history()[0])
        self.assertTrue(studio.listening_history()[0]["synthetic_guide"])
        alt = Path(result["alternative"])
        saved = alt.read_bytes()
        alt.write_bytes(b"altered")
        with self.assertRaisesRegex(ValueError, "MIDI changed"):
            studio.blind_choice(trial, "A")
        alt.write_bytes(saved)
        answer = studio.blind_choice(trial, "A", "synthetic fixture only")
        self.assertEqual(answer["arrangement_choice"], "driving")
        self.assertFalse(answer["release_approved"])
        summary = studio.arrangement_preferences()
        self.assertEqual(summary["counts"]["driving"], 1)
        self.assertIsNone(summary["recommendation"])
        self.assertEqual(studio.vocal_preferences()["trial_ids"], [])
        alt.write_bytes(b"changed after voting")
        filtered = studio.arrangement_preferences()
        self.assertEqual(filtered["unverified"], 1)
        self.assertEqual(filtered["trial_ids"], [])
        self.assertIsNone(filtered["recommendation"])
        alt.write_bytes(saved)
        with self.assertRaisesRegex(ValueError, "answered"):
            studio.blind_choice(trial, "B")

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg required")
    async def test_swing_pair_and_learning(self):
        studio.save_preference("style", "Fixture")
        with patch("listening.secrets.randbelow", return_value=1):
            result = await studio.region_arrangement(self.work, 1, "C major", "compare_swing")
        alt = json.loads(Path(result["evidence"]).read_text())["alternative"]
        self.assertEqual(alt["feel"], "swing")
        self.assertEqual(alt["midi_sha256"], check_layers(
            Path(result["alternative"]), alt["layers"], {"Bass": 33, "Pluck": 24}
        ))
        trial = result["preview"]["trial"]
        self.assertNotIn("mapping", trial)
        answer = studio.blind_choice(trial["trial"], "A", "simulated")
        self.assertEqual(answer["arrangement_choice"], "swing")
        self.assertFalse(studio.arrangement_preferences()["trial_ids"])
        pattern = studio.arrangement_preferences(alternative="swing")
        self.assertEqual(pattern["counts"]["swing"], 1)
        self.assertIsNone(pattern["recommendation"])
        learned = await studio.region_arrangement(self.work, 1, "C major", "learn_swing", False)
        self.assertEqual(learned["feel"], "sparse")
        self.assertEqual(json.loads(Path(learned["evidence"]).read_text())["preference"], pattern)
        with self.assertRaises(ValueError):
            studio.arrangement_preferences(alternative="unknown")
        self.assertEqual(self.path.read_bytes(), chords())

    async def test_no_match(self):
        report = await studio.project_sketch(
            self.work, {"regions": []}, "C major", 0, "sparse"
        )
        self.assertEqual(report["status"], "no eligible chord region")
        self.assertFalse(report["included_in_bounce"])
        with self.assertRaisesRegex(ValueError, "arrangement key"):
            await studio.project_production_pass("Chords.band", chord_region=1)

    async def test_midi_only(self):
        result = await studio.region_arrangement(self.work, 1, "C major", preview=False)
        self.assertIsNone(result["preview"])
        evidence = json.loads(Path(result["evidence"]).read_text())
        notes = evidence["layers"]
        self.assertEqual(notes["Bass"][0]["pitch"], 40)
        notes["Bass"][0]["pitch"] += 1
        with self.assertRaisesRegex(ValueError, "events differ"):
            check_layers(Path(result["output"]), notes, {"Bass": 33, "Pluck": 24})
        self.assertFalse(list(Path(result["output"]).parent.glob("*.wav")))
        self.path.write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "Original"):
            await studio.region_arrangement(self.work, 1, "C major", preview=False)
