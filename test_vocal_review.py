"""Isolated synthetic tones and noise, no private recordings or listener votes."""

import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
from scipy.io import wavfile

from jobs import enqueue_production, review_status, worker
from production import diagnose_audio, production_pass
from vocal_review import _compare_entries, _track, analyse_lead, vocal_review


def tone(hz=220, delay=0, rate=24000):
    t = np.arange(rate * 4) / rate
    x = np.sin(2 * np.pi * t * hz) + 0.45 * np.sin(2 * np.pi * t * hz * 2)
    return np.where((t >= 1 + delay) & (t < 3 + delay), 0.18 * x, 0)[:, None]


def save(path, x, rate=24000):
    wavfile.write(path, rate, np.round(x * 32767).astype("int16"))


class Lead(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(
            patch.dict(os.environ, LGMS_AUDIO_ROOT=str(self.root), HOME=str(self.root))
        )

    def test_harmonics_with_noise(self):
        rng = np.random.default_rng(1)
        for sr in (16000, 44100, 48000):
            t = np.arange(sr * 2) / sr
            for hz in (82.4, 110, 175, 221.3, 329.6, 440, 587.3, 783.9):
                with self.subTest(rate=sr, hz=hz):
                    a = (
                        0.13 * np.sin(2 * np.pi * hz * t)
                        + 0.06 * np.sin(4 * np.pi * hz * t)
                        + 0.03 * np.sin(6 * np.pi * hz * t)
                        + 0.003 * rng.normal(size=len(t))
                    )
                    track, _, _ = _track(a[:, None], sr)
                    self.assertGreater(np.isfinite(track).mean(), 0.95)
                    self.assertLess(
                        abs(np.nanmedian(track) - 1200 * np.log2(hz / 440)), 5
                    )

    def test_offsets(self):
        for shift, delay in ((35, 0.12), (-37, -0.08)):
            with self.subTest(shift=shift):
                result = analyse_lead(
                    tone(220 * 2 ** (shift / 1200), delay), 24000, tone()
                )
                json.dumps(result, allow_nan=False)
                self.assertEqual(result["entries"]["paired"], 1)
                entry = result["entries"]["events"][0]
                self.assertAlmostEqual(entry["offset_ms"], delay * 1000, delta=20)
                event = result["pitch"]["events"][0]
                self.assertAlmostEqual(event["offset_cents"], shift, delta=1)
                self.assertGreater(event["periodicity"], 0.9)
                self.assertGreaterEqual(event["start_s"], 0.94)

    def test_different_register(self):
        result = analyse_lead(tone(440), 24000, tone())
        event = result["pitch"]["events"][0]
        self.assertEqual(event["check"], "different pitch or register")
        self.assertAlmostEqual(event["offset_cents"], 1200, delta=2)

    def test_unmatched(self):
        result = analyse_lead(tone(delay=0.4), 24000, tone())
        self.assertEqual(result["entries"]["paired"], 0)
        self.assertFalse(result["entries"]["events"])
        a = np.full(150, np.nan)
        b = a.copy()
        a[40:70] = 0
        b[30:40] = 0
        b[50:65] = 0
        self.assertEqual(_compare_entries(a, b)["paired"], 0)

    def test_tuning_and_stereo(self):
        for rate in (16000, 44100, 48000):
            y = tone(432, rate=rate)
            x = np.column_stack((y * 0.5, -y))
            tuned = analyse_lead(x, rate, tuning=432)
            self.assertEqual(tuned["channel"], 2)
            self.assertEqual(tuned["pitch"]["stable_spans"], 1)
            self.assertFalse(tuned["pitch"]["events"])
            offset = analyse_lead(x, rate)["pitch"]["events"][0]["offset_cents"]
            self.assertAlmostEqual(offset, -31.77, delta=1.5)

    def test_avoid_unstable(self):
        t = np.arange(96000)[:, None] / 24000
        vibrato = 0.2 * np.sin(2 * np.pi * 220 * t + np.sin(2 * np.pi * 5 * t) * 1.25)
        for data in (
            np.zeros_like(t),
            np.random.default_rng(27).normal(0, 0.02, t.shape),
            vibrato,
            0.2 * np.sin(2 * np.pi * (220 * t + 25 * t * t)),
        ):
            result = analyse_lead(data, 24000)
            self.assertEqual(result["pitch"]["stable_spans"], 0)
            self.assertFalse(result["pitch"]["events"])

    def test_after_30s(self):
        x = np.vstack((np.zeros((24000 * 31, 1)), tone(432)))
        save(self.root / "lead.wav", x)
        result = vocal_review("lead.wav")
        self.assertGreater(result["pitch"]["events"][0]["start_s"], 31)

    @unittest.skipUnless(
        shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg required"
    )
    def test_guide_excluded_from_mix(self):
        save(self.root / "lead.wav", tone(225, 0.12))
        save(self.root / "guide.wav", tone(220))
        save(self.root / "reference.wav", tone(300))
        t = np.arange(96000) / 24000
        save(self.root / "bed.wav", 0.08 * np.sin(2 * np.pi * 810 * t))
        result = production_pass(
            "bed.wav",
            vocal="lead.wav",
            guide="guide.wav",
            reference="reference.wav",
            vocal_chain="dry",
        )
        root = Path(result["folder"])
        self.assertEqual(
            result["diagnosis"]["vocal_review"]["entries"]["events"][0]["offset_ms"],
            120,
        )
        self.assertEqual(
            result["reference_comparison"]["reference_sha256"],
            result["input_backups"]["reference"],
        )
        self.assertIn("+120 ms", Path(result["report"]).read_text())
        saved = (root / "Inputs" / "guide.wav").read_bytes()
        self.assertEqual(saved, (self.root / "guide.wav").read_bytes())
        bed = wavfile.read(self.root / "bed.wav")[1].astype(float) / 32768
        lead = wavfile.read(self.root / "lead.wav")[1].astype(float) / 32768
        mix = wavfile.read(root / "VocalMix.wav")[1] / 2**31
        np.testing.assert_allclose(mix, bed + lead, atol=1e-7)
        self.assertFalse(result["release_approved"])
        self.assertIsNone(result["pitch_preview"])
        self.assertIsNone(result["timing_preview"])
        self.assertFalse((root / "Timing").exists())
        self.assertFalse((root / "Pitch").exists())

    @unittest.skipUnless(shutil.which("ffprobe"), "ffprobe required")
    def test_guard_guide(self):
        for name, hz in (("bed", 807), ("lead", 220), ("guide", 225)):
            save(self.root / (name + ".wav"), tone(hz))
        save(self.root / "short.wav", tone()[:40000])
        for fn in (production_pass, enqueue_production):
            with self.assertRaisesRegex(ValueError, "guide"):
                fn("bed.wav", guide="guide.wav")
            with self.assertRaisesRegex(ValueError, "guide"):
                fn("bed.wav", vocal="lead.wav", guide="short.wav")
        job = enqueue_production("bed.wav", vocal="lead.wav", guide="guide.wav")["job"]
        (self.root / "guide.wav").write_bytes(b"changed")
        self.assertTrue(worker())
        self.assertEqual(review_status(job)["state"], "failed")
        self.assertFalse(list(self.root.glob("LGMS-Pass-*")))

    def test_no_writes(self):
        save(self.root / "lead.wav", tone(432))
        save(self.root / "guide.wav", tone(440))
        before = {p: p.read_bytes() for p in self.root.iterdir()}
        self.assertEqual(vocal_review("lead.wav", "guide.wav")["basis"], "guide")
        report = diagnose_audio("guide.wav", vocal="lead.wav")
        self.assertEqual(report["vocal_review"]["pitch"]["flagged"], 1)
        self.assertEqual(before, {p: p.read_bytes() for p in self.root.iterdir()})
        for kwargs in (
            {"guide": "lead.wav"},
            {"a4_hz": 0},
            {"guide": "guide.wav", "a4_hz": 432},
        ):
            with self.assertRaises(ValueError):
                vocal_review("lead.wav", **kwargs)
        save(self.root / "short.wav", tone()[:30000])
        with self.assertRaisesRegex(ValueError, "Align"):
            vocal_review("lead.wav", "short.wav")
        with self.assertRaises(ValueError):
            vocal_review("../outside.wav")
        with (
            patch("vocal_review.digest", side_effect=["a", "b"]),
            self.assertRaisesRegex(ValueError, "changed"),
        ):
            vocal_review("lead.wav")


class LeadMCP(unittest.IsolatedAsyncioTestCase):
    async def test_local_call(self):
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client

        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        save(root / "Guide.wav", tone())
        save(root / "Lead.wav", tone(225, 0.12))
        before = {p: p.read_bytes() for p in root.glob("*.wav")}
        config = StdioServerParameters(
            command=sys.executable,
            args=[str(Path(__file__).resolve().with_name("studio.py"))],
            env={**os.environ, "HOME": str(root), "LGMS_AUDIO_ROOT": str(root)},
        )
        async with stdio_client(config) as streams, ClientSession(*streams) as client:
            await client.initialize()
            result = await client.call_tool(
                "vocal_review", {"source": "Lead.wav", "guide": "Guide.wav"}
            )
            self.assertFalse(result.isError, result.content)
            info = result.structuredContent or json.loads(result.content[0].text)
            self.assertEqual(info["entries"]["events"][0]["offset_ms"], 120)
            self.assertEqual(info["pitch"]["flagged"], 1)
            self.assertEqual(len(info["input_sha256"]), 2)
        self.assertEqual(before, {p: p.read_bytes() for p in root.glob("*.wav")})
