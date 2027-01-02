"""Tonal analysis tests on isolated, synthetic chord fixtures. No recordings."""

import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
from scipy.io import wavfile

import jobs
from harmonic_map import analyse, harmonic_map, report_html
from vendor.svedki.analysis.gbanalyze.tonality import TONICS

RATE = 16000


def fixture(root=0, minor=False, rate=RATE):
    offsets = (
        ((0, 3, 7), (0, 5, 8), (2, 7, 10), (0, 3, 7))
        if minor
        else ((0, 4, 7), (0, 5, 9), (2, 7, 11), (0, 4, 7))
    )
    t = np.arange(2 * rate) / rate
    return np.concatenate(
        [
            sum(
                0.07 * np.sin(2 * np.pi * 440 * 2 ** ((root + pc - 9) / 12) * t)
                for pc in group
            )
            for group in offsets
        ]
    )


class Map(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(
            patch.dict(os.environ, HOME=str(self.root), LGMS_AUDIO_ROOT=str(self.root))
        )
        self.path = self.root / "Test.wav"

    def test_all_keys(self):
        for root, tonic in enumerate(TONICS):
            for minor in (True, False):
                with self.subTest(tonic=tonic, minor=minor):
                    x = fixture(root, minor)
                    label = tonic + (" minor" if minor else " major")
                    result = analyse(x[:, None], RATE, "mix")
                    self.assertEqual(result["overall"]["key"], label)
                    self.assertEqual(result["triads"][0]["chord"], label)
                    self.assertEqual(result["triads"][-1]["end_frame"], len(x))
                    self.assertEqual(result["triads"][1]["start_frame"], 2 * RATE)

    def test_after_first_minute(self):
        x = np.r_[np.tile(fixture(), 8), np.tile(fixture(6, True), 2)]
        stereo = np.column_stack((x, -x))
        wavfile.write(self.path, RATE, (stereo * 32767).astype(np.int16))
        before = self.path.read_bytes()
        result = harmonic_map("Test.wav")
        self.assertEqual(
            result["possible_changes"],
            [
                {
                    "at_frame": 64 * RATE,
                    "at_s": 64.0,
                    "from": "C major",
                    "to": "Gb minor",
                }
            ],
        )
        self.assertIsNone(result["overall"]["key"])
        self.assertIn("64.00 s", report_html(result))
        self.assertEqual(before, self.path.read_bytes())
        self.assertEqual(list(self.root.iterdir()), [self.path])

    def test_ambiguous(self):
        t = np.arange(RATE * 6) / RATE
        for x in (
            np.zeros_like(t),
            np.sin(2 * np.pi * 440 * t),
            np.random.default_rng(8).normal(0, 0.01, len(t)),
            np.tile(fixture()[: RATE * 2], 3),
        ):
            data = analyse(x[:, None], RATE, "mix")
            self.assertIsNone(data["overall"]["key"])
            self.assertFalse(data["possible_changes"])
            json.dumps(data, allow_nan=False)
        scale = sum(
            0.05 * np.sin(2 * np.pi * 440 * 2 ** ((pc - 9) / 12) * t)
            for pc in [0, 2, 4, 5, 7, 9, 11]
        )
        result = analyse(scale[:, None], RATE, "mix")
        self.assertIsNone(result["overall"]["key"])
        self.assertLess(result["overall"]["margin"], 0.09)
        self.assertFalse(result["triads"])

    def test_only_backing(self):
        from production import diagnose_audio

        wavfile.write(self.path, RATE, (fixture(1) * 32767).astype(np.int16))
        wavfile.write(
            self.root / "Lead.wav", RATE, (fixture(7, True) * 32767).astype(np.int16)
        )
        record = diagnose_audio("Test.wav", "Lead.wav")["harmonic_map"]
        self.assertEqual(record["track"], "backing")
        self.assertEqual(record["overall"]["key"], "Db major")

    def test_gap_and_short_change(self):
        x = np.r_[
            np.tile(fixture(), 2),
            fixture(4, True),
            np.zeros(8 * RATE),
            fixture()[: 2 * RATE],
            np.zeros(RATE),
        ]
        record = analyse(x[:, None], RATE, "mix")
        self.assertEqual(record["sections"][-1]["end_s"], 35)
        self.assertEqual(record["triads"][-1]["start_s"], 32)
        self.assertEqual(record["triads"][-1]["end_s"], 34)
        self.assertFalse(record["possible_changes"])

    def test_declared(self):
        rate = 44100
        x = fixture(1, False, rate)[:, None]
        for label, relation in (
            ("C# major", "match"),
            ("Bb minor", "relative"),
            ("Db minor", "parallel"),
            ("F major", "mismatch"),
        ):
            self.assertEqual(analyse(x, rate, "backing", label)["relation"], relation)
        with self.assertRaises(ValueError):
            analyse(x, rate, "mix", "invalid")

    @unittest.skipUnless(
        shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg required"
    )
    def test_worker(self):
        wavfile.write(self.path, RATE, (fixture() * 32767).astype(np.int16))
        job = jobs.enqueue_production("Test.wav")["job"]
        self.assertTrue(jobs.worker())
        result = jobs.review_result(job)
        self.assertEqual(
            result["diagnosis"]["harmonic_map"]["overall"]["key"], "C major"
        )
        page = Path(result["report"])
        self.assertIn("Harmonic map · mix", page.read_text())
        manifest = page.parent / "Production.json"
        data = json.loads(manifest.read_text())
        data["diagnosis"]["harmonic_map"]["overall"]["key"] = "D major"
        manifest.write_text(json.dumps(data))
        with self.assertRaisesRegex(ValueError, "Harmonic map"):
            jobs.review_result(job)


class Transport(unittest.IsolatedAsyncioTestCase):
    async def test_stdio(self):
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client

        from desktop import package

        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(
            patch.dict(os.environ, HOME=str(root), LGMS_AUDIO_ROOT=str(root))
        )
        wavfile.write(
            root / "Fixture.wav", RATE, (fixture(2, True) * 32767).astype(np.int16)
        )
        _, config = package(root, "lgms-studio-mac")
        async with (
            stdio_client(StdioServerParameters(**config)) as streams,
            ClientSession(*streams) as client,
        ):
            await client.initialize()
            result = await client.call_tool(
                "harmonic_map", {"source": "Fixture.wav", "declared_key": "F major"}
            )
            self.assertFalse(result.isError, result.content)
            data = result.structuredContent or json.loads(result.content[0].text)
            self.assertEqual(data["relation"], "relative")
            self.assertEqual(data["overall"]["key"], "D minor")
