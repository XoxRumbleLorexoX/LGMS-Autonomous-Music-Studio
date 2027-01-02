"""Transition fixtures made from test tones, gaps and isolated spikes."""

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
from production import diagnose_audio
from structure import analyse, report_html, transition_map

RATE = 16000


def tone(hz, seconds=6, rate=RATE):
    return 0.12 * np.sin(2 * np.pi * hz * np.arange(int(seconds * rate)) / rate)


class Cues(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(
            patch.dict(os.environ, HOME=str(self.root), LGMS_AUDIO_ROOT=str(self.root))
        )
        self.src = self.root / "Fixture.wav"
        self.x = tone(440)
        wavfile.write(
            self.src,
            RATE,
            (32767 * np.r_[self.x, tone(85), tone(85) * 0.25]).astype(np.int16),
        )

    def test_baseline(self):
        initial = self.src.read_bytes()
        record = transition_map("Fixture.wav")
        first, second = record["transitions"]
        self.assertEqual(first["at_s"], 6)
        self.assertTrue(first["balance_cue"])
        self.assertAlmostEqual(first["level_change_db"], 0)
        self.assertFalse(first["level_cue"])
        self.assertEqual(second["at_s"], 12)
        # Compare against the quantised PCM, including truncation to int16.
        samples = wavfile.read(self.src)[1].astype(float)
        expected = 20 * np.log10(
            np.linalg.norm(samples[12 * RATE :])
            / np.linalg.norm(samples[6 * RATE : 12 * RATE])
        )
        self.assertAlmostEqual(second["level_change_db"], expected, places=2)
        self.assertAlmostEqual(second["level_change_db"], -12.04, delta=0.02)
        self.assertFalse(second["balance_cue"])
        self.assertEqual(record["listen_first_s"], [6.0, 12.0])
        self.assertEqual(self.src.read_bytes(), initial)
        self.assertEqual(list(self.root.iterdir()), [self.src])
        page = report_html(record)
        self.assertIn("<svg", page)
        self.assertIn("6.0 s", page)
        self.assertIn("percentage points", page)

    def test_short_and_spikes(self):
        for x in (
            self.x[:1],
            np.zeros(RATE),
            np.r_[self.x, 6 * self.x[:8000], self.x],
            self.x,
        ):
            result = analyse(x[:, None], RATE, "mix")
            self.assertEqual(result["transitions"], [])
            self.assertEqual(result["internal_gaps"], [])
            json.dumps(result, allow_nan=False)

    def test_gap(self):
        silence = np.zeros(RATE * 2)
        x = np.r_[silence, self.x, silence, self.x, silence]
        record = analyse(np.column_stack((x, -x)), RATE, "mix")
        self.assertEqual(record["internal_gaps"], [{"start_s": 8.0, "end_s": 10.0}])
        self.assertFalse(record["transitions"])
        from xml.etree import ElementTree

        html = report_html(record)
        self.assertIn("8.00–10.00", html)
        svg = ElementTree.fromstring(
            html[html.index("<svg") : html.index("</svg>") + 6]
        )
        self.assertEqual(len(svg.findall("text")), 5)
        self.assertEqual(svg.find("rect/title").text, "Quiet gap at 8.0 s")

    def test_after_one_minute(self):
        x = np.r_[tone(120, 63, 16001), tone(2800, 4, 16001)]
        record = analyse(x[:, None], 16001, "mix")
        self.assertEqual(record["listen_first_s"], [63])
        self.assertEqual(record["duration_s"], 67)
        self.assertEqual(len(record["rms_dbfs"]), 134)

    def test_limit(self):
        x = np.tile(np.r_[tone(420, 3), tone(420, 3) * 0.2], 36)
        record = analyse(x[:, None], RATE, "mix")
        self.assertEqual(record["transition_count"], 71)
        self.assertEqual(len(record["transitions"]), 60)
        self.assertEqual(len(record["listen_first_s"]), 3)

    def test_backing(self):
        wavfile.write(
            self.root / "voice.wav", RATE, (tone(220, 18) * 32767).astype(np.int16)
        )
        record = diagnose_audio("Fixture.wav", "voice.wav")["transition_map"]
        self.assertEqual(record["track"], "backing")
        self.assertEqual(record["transition_count"], 2)

    @unittest.skipUnless(
        shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg required"
    )
    def test_worker(self):
        job = jobs.enqueue_production("Fixture.wav")["job"]
        self.assertTrue(jobs.worker())
        result = jobs.review_result(job)
        page = Path(result["report"])
        self.assertIn("Arrangement cues · mix", page.read_text())
        self.assertEqual(result["diagnosis"]["transition_map"]["transition_count"], 2)
        preview = result["transition_preview"]
        self.assertEqual(preview["status"], "preview", preview)
        self.assertEqual(len(preview["edits"]), 1)
        self.assertAlmostEqual(preview["edits"][0]["at_s"], 12, delta=0.002)
        self.assertIn("Transition/B.wav", page.read_text())
        self.assertFalse(preview["applied_to_mix"])
        audio = page.parent / "Transition/Alternative.wav"
        original = audio.read_bytes()
        audio.write_bytes(b"modified")
        with self.assertRaisesRegex(ValueError, "Transition preview changed"):
            jobs.review_result(job)
        audio.write_bytes(original)
        manifest = page.parent / "Production.json"
        data = json.loads(manifest.read_text())
        data["diagnosis"]["transition_map"]["transitions"][0]["at_s"] = 1.5
        manifest.write_text(json.dumps(data))
        with self.assertRaisesRegex(ValueError, "Transition map"):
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
            root / "Fixture.wav",
            RATE,
            (np.r_[tone(120), tone(2200)] * 32767).astype(np.int16),
        )
        _, config = package(root, "lgms-studio-mac")
        async with (
            stdio_client(StdioServerParameters(**config)) as streams,
            ClientSession(*streams) as client,
        ):
            await client.initialize()
            response = await client.call_tool(
                "transition_map", {"source": "Fixture.wav"}
            )
            self.assertFalse(response.isError, response.content)
            data = response.structuredContent or json.loads(response.content[0].text)
            self.assertEqual(data["listen_first_s"], [6])
