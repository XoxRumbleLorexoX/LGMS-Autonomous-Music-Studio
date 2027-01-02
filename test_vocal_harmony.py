import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
from scipy.io import wavfile

from bounce import digest
from composition import render
from vocal_harmony import _check_midi, _notes, vocal_harmony_preview

RATE = 24000
MEDIA = shutil.which("ffmpeg") and shutil.which("ffprobe")


def tone(note, seconds=1):
    t = np.arange(round(RATE * seconds)) / RATE
    return 0.16 * np.sin(2 * np.pi * 440 * 2 ** ((note - 69) / 12) * t)


def voice():
    return np.r_[tone(60), np.zeros(RATE), tone(64), tone(67)]


class Harmony(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(
            patch.dict(os.environ, HOME=str(self.root), LGMS_AUDIO_ROOT=str(self.root))
        )
        self.src = self.root / "Lead.wav"

    def test_scale_wrap_and_timing(self):
        x = voice()
        stereo = np.stack((np.zeros_like(x), x), axis=1)
        for key, mode, direction, pitches in (
            (0, "major", "below", [57, 60, 64]),
            (0, "major", "above", [64, 67, 71]),
            (9, "minor", "above", [64, 67, 71]),
            (5, "major", "above", [64, 67, 70]),
        ):
            notes, channel = _notes(stereo, RATE, (key, mode), direction, 100)
            self.assertEqual(channel, 2)
            self.assertEqual([n["pitch"] for n in notes], pitches)
            for event in notes:
                self.assertAlmostEqual(
                    event["start"] / 800, event["start_s"], delta=0.001
                )
                self.assertGreaterEqual(event["periodicity"], 0.92)

    def test_skip(self):
        for x in (
            np.zeros(RATE),
            tone(61),
            np.r_[tone(60, 0.09), np.zeros(RATE)],
            np.random.default_rng(8).normal(0, 0.01, RATE),
        ):
            wavfile.write(self.src, RATE, (x * 32767).astype(np.int16))
            result = vocal_harmony_preview(self.src.name, "C major", 110)
            self.assertEqual(result["status"], "skipped")
            self.assertFalse(result["applied_to_mix"])
        self.assertEqual(list(self.root.iterdir()), [self.src])

    def test_midi_readback(self):
        notes, _ = _notes(voice()[:, None], RATE, (0, "major"), "above", 93.5)
        path = self.root / "V.mid"
        render(notes, path, 93.5)
        _check_midi(path, notes, 93.5)
        notes[-1]["pitch"] += 1
        with self.assertRaisesRegex(ValueError, "planned"):
            _check_midi(path, notes, 93.5)

    @unittest.skipUnless(MEDIA, "FFmpeg required")
    def test_with_backing(self):
        bed = self.root / "Bed.wav"
        chord = sum(tone(n, 4) for n in (60, 64, 67))
        wavfile.write(
            bed,
            RATE,
            (np.stack((chord, chord * 0.75), axis=1) * 32767).astype(np.int16),
        )
        wavfile.write(self.src, RATE, (voice() * 32767).astype(np.int16))
        result = vocal_harmony_preview("Lead.wav", "C major", 100, backing="Bed.wav")
        self.assertTrue(result["backing_included"])
        self.assertEqual(result["conflicts_skipped"], 1)
        self.assertEqual(result["note_count"], 2)
        folder = Path(result["folder"])
        self.assertEqual(digest(bed), digest(folder / "Inputs/source.wav"))
        self.assertEqual(digest(self.src), digest(folder / "Inputs/vocal.wav"))
        self.assertFalse(np.any(wavfile.read(result["guide"])[1][:RATE]))
        before = wavfile.read(folder / "Balance.wav")[1].astype(float) / 2**31
        after = wavfile.read(result["layered"])[1] / 2**31
        guide = wavfile.read(result["guide"])[1][:, None] / 2**31
        np.testing.assert_allclose(
            after, before + guide * result["mix_gain"], atol=1e-7
        )
        pair = result["previews"]
        self.assertLessEqual(abs(pair["A"]["lufs"] - pair["B"]["lufs"]), 0.2)

    def test_all_conflicts_skip(self):
        bed = self.root / "Bed.wav"
        chord = sum(tone(n, 4) for n in (60, 64, 67))
        wavfile.write(bed, RATE, (chord * 32767).astype(np.int16))
        wavfile.write(self.src, RATE, (tone(60, 4) * 32767).astype(np.int16))
        result = vocal_harmony_preview("Lead.wav", "C major", 95, backing=bed.name)
        self.assertEqual(result["status"], "skipped")
        self.assertEqual(result["conflicts_skipped"], 1)
        self.assertFalse(list(self.root.glob("LGMS-Harmony-*")))

    def test_bad_backing(self):
        wavfile.write(self.src, RATE, (voice() * 32767).astype(np.int16))
        wavfile.write(
            self.root / "Short.wav", RATE, (tone(60) * 32767).astype(np.int16)
        )
        for name in ("Lead.wav", "Short.wav"):
            with self.assertRaises(ValueError):
                vocal_harmony_preview("Lead.wav", "C major", 90, backing=name)
        self.assertFalse(list(self.root.glob("LGMS-Harmony-*")))

    def test_guards(self):
        for args in (
            ("Gb", 90, "above"),
            ("A minor", 10, "below"),
            ("C major", 90, "wrong"),
        ):
            with self.assertRaises(ValueError):
                vocal_harmony_preview(self.src.name, *args)
        with self.assertRaises(ValueError):
            vocal_harmony_preview("Copy.band/Lead.wav", "F major", 90)


@unittest.skipUnless(MEDIA, "FFmpeg required")
class Transport(unittest.IsolatedAsyncioTestCase):
    async def test_stdio(self):
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client

        from desktop import package

        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(
            patch.dict(os.environ, HOME=str(root), LGMS_AUDIO_ROOT=str(root))
        )
        src = root / "Lead.wav"
        x = voice()
        wavfile.write(
            src, RATE, (np.stack((x, x * 0.6), axis=1) * 32767).astype(np.int16)
        )
        sha = digest(src)
        _, config = package(root, "lgms-studio-mac")
        async with (
            stdio_client(StdioServerParameters(**config)) as streams,
            ClientSession(*streams) as client,
        ):
            await client.initialize()
            response = await client.call_tool(
                "vocal_harmony_preview",
                {"source": src.name, "key": "C major", "bpm": 120},
            )
            self.assertFalse(response.isError, response.content)
            result = response.structuredContent or json.loads(response.content[0].text)
        self.assertEqual(result["status"], "preview")
        folder = Path(result["folder"])
        self.assertEqual(digest(src), sha)
        self.assertEqual(digest(folder / "Inputs/source.wav"), sha)
        self.assertTrue(result["synthetic_guide"])
        self.assertFalse(result["release_approved"])
        notes = json.loads((folder / "Harmony.json").read_text())["notes"]
        self.assertEqual([n["pitch"] for n in notes], [57, 60, 64])
        _check_midi(Path(result["midi"]), notes, 120)
        for name, expected in result["sha256"].items():
            self.assertEqual(digest(folder / name), expected)
        rate, guide = wavfile.read(result["guide"])
        self.assertEqual((rate, len(guide)), (RATE, len(x)))
        self.assertTrue(np.any(guide))
        self.assertFalse(np.any(guide[RATE + 2000 : 2 * RATE - 2000]))
        mix = wavfile.read(result["layered"])[1] / 2**31
        expected = (wavfile.read(src)[1] / 32768 + guide[:, None] / 2**31) * result[
            "mix_gain"
        ]
        np.testing.assert_allclose(mix, expected, atol=1e-7)
        pair = result["previews"]
        self.assertLessEqual(abs(pair["A"]["lufs"] - pair["B"]["lufs"]), 0.2)
        for label in "AB":
            self.assertEqual(digest(folder / (label + ".wav")), pair[label]["sha256"])
