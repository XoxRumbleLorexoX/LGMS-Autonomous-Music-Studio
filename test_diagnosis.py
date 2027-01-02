import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
from scipy.io import wavfile

from diagnosis import diagnose
from production import diagnose_audio


class Diagnosis(unittest.TestCase):
    rate = 16000

    def tone(self, hz, seconds):
        return np.sin(np.arange(seconds * self.rate) * 2 * np.pi * hz / self.rate)[
            :, None
        ]

    def test_phase_and_peak(self):
        x = np.tile(self.tone(800, 4) * 0.12, (1, 2))
        x[20000:28000, 1] *= -1
        x[50000:50007, 0] = 1
        result = diagnose(x, self.rate)
        json.dumps(result, allow_nan=False)
        phase, peak = result["findings"]
        self.assertEqual(
            (phase["track"], phase["issue"], phase["start_s"], phase["end_s"]),
            ("mix", "mono_loss", 1.25, 1.75),
        )
        self.assertEqual(peak["evidence"], {"channel": 1, "samples_in_window": 7})
        self.assertEqual(peak["start_s"], 3)
        self.assertEqual(peak["severity"], "high")

    def test_tone(self):
        x = np.zeros((7 * self.rate, 2))
        for hz in (50, 60):
            x[self.rate : 5 * self.rate, 1] = 0.03 * self.tone(hz, 4)[:, 0]
            result = diagnose(x, self.rate)
            self.assertEqual(result["event_count"], 1)
            f = result["findings"][0]
            self.assertEqual((f["start_s"], f["end_s"], f["confidence"]), (1, 5, "low"))
            self.assertEqual(f["evidence"]["hz"], hz)
            self.assertEqual(f["evidence"]["channel"], 2)
            self.assertFalse(diagnose(x[: self.rate * 3], self.rate)["findings"])

    def test_overlap(self):
        voice = self.tone(2350, 3) * 0.05
        bed = self.tone(2500, 3) * 0.1
        voice[: self.rate] = 0
        bed[2 * self.rate :] = 0
        result = diagnose(bed, self.rate, voice)
        f = result["findings"][0]
        self.assertEqual(
            (f["start_s"], f["end_s"], f["track"]), (1, 2, "lead + backing")
        )
        self.assertEqual(f["evidence"]["band_hz"], [2200, 3200])
        self.assertAlmostEqual(f["evidence"]["backing_over_lead_db"], 6.02, places=1)
        self.assertFalse(
            diagnose(self.tone(1200, 3) * 0.1, self.rate, voice)["findings"]
        )
        self.assertFalse(diagnose(bed, self.rate, np.zeros_like(voice))["findings"])

    def test_stem_cancel(self):
        vocal = self.tone(770, 2) * 0.2
        bed = np.column_stack((self.tone(880, 2), vocal)) * np.array([0.2, 1])
        bed[8000:16000, 1] *= -1
        result = diagnose(bed, self.rate, vocal)
        self.assertEqual(result["event_count"], 1)
        issue = result["findings"][0]
        self.assertEqual(issue["issue"], "stem_cancellation")
        self.assertEqual(issue["evidence"]["channel"], 2)
        self.assertEqual((issue["start_s"], issue["end_s"]), (0.5, 1.0))

    def test_read_only(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.dict(os.environ, LGMS_AUDIO_ROOT=tmp),
        ):
            p = Path(tmp) / "mix.wav"
            wavfile.write(p, self.rate, (self.tone(50, 4) * 4000).astype("int16"))
            before = p.read_bytes()
            self.assertEqual(diagnose_audio("mix.wav")["event_count"], 1)
            self.assertEqual(list(Path(tmp).iterdir()), [p])
            self.assertEqual(before, p.read_bytes())
            with self.assertRaises(ValueError):
                diagnose_audio("mix.wav", "mix.wav")
            with self.assertRaises(ValueError):
                diagnose_audio("../outside.wav")

    def test_rank_before_display_limit(self):
        x = np.zeros((self.rate * 35, 2), np.float32)
        x[: self.rate * 32, 0].reshape(-1, 8000)[:, :4] = 1
        x[-self.rate :, 0] = self.tone(800, 1)[:, 0] * 0.1
        x[-self.rate :, 1] = -x[-self.rate :, 0]
        report = diagnose(x, self.rate)
        self.assertEqual(len(report["findings"]), 60)
        order = report["listening_order"]
        self.assertEqual(len(set(order)), 3)
        self.assertEqual(report["findings"][order[0]]["issue"], "mono_loss")
        self.assertEqual(report["findings"][order[1]]["issue"], "near_full_scale")

    def test_bound(self):
        x = np.zeros((self.rate * 32, 1), np.float32)
        x.reshape(-1, 8000)[:, :4] = 1
        result = diagnose(x, self.rate)
        self.assertEqual(result["event_count"], 64)
        self.assertEqual(len(result["findings"]), 60)


class DiagnosisServer(unittest.IsolatedAsyncioTestCase):
    async def test_packaged_tool(self):
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client

        from desktop import package

        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.dict(os.environ, LGMS_AUDIO_ROOT=tmp),
        ):
            root = Path(tmp)
            audio = np.zeros((16000, 2), dtype=np.int16)
            audio[8000:12000, 0] = 3000
            audio[8000:12000, 1] = -3000
            wavfile.write(root / "test.wav", 16000, audio)
            _, config = package(root, "lgms-studio-mac")
            async with (
                stdio_client(StdioServerParameters(**config)) as streams,
                ClientSession(*streams) as client,
            ):
                await client.initialize()
                result = await client.call_tool(
                    "diagnose_audio", {"source": "test.wav"}
                )
                self.assertFalse(result.isError, result.content)
                data = result.structuredContent or json.loads(result.content[0].text)
                self.assertEqual(data["event_count"], 1)
                self.assertEqual(data["findings"][0]["issue"], "mono_loss")
                self.assertEqual(data["findings"][0]["start_s"], 0.5)
