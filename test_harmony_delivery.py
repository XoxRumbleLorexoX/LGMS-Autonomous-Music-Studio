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
import listening
from delivery_inventory import verify_delivery
from production import production_pass
from vocal_harmony import _notes, delivery_files, harmony_request

OPTIONS = {"key": "C major", "bpm": 100, "direction": "above"}


class Options(unittest.TestCase):
    def test_invalid(self):
        for options in (
            {},
            {"key": "E minor"},
            dict(OPTIONS, bpm=True),
            dict(OPTIONS, direction="side"),
            dict(OPTIONS, extra=True),
            dict(OPTIONS, bpm=float("nan")),
        ):
            with self.assertRaises(ValueError):
                harmony_request("voice.wav", options)
        for action in (jobs.enqueue_production, production_pass):
            with self.assertRaisesRegex(ValueError, "isolated vocal"):
                action("source.wav", harmony=OPTIONS)

    def test_pitch_eligibility(self):
        # A pitch correction candidate may still fall outside harmony tolerance.
        t = np.arange(72000) / 24000
        for hz, expected in ((225, 0), (224, 1)):
            x = np.where((t >= 0.62) & (t < 2.42), np.sin(2 * np.pi * hz * t) * 3000, 0)
            audio = x.astype("int16").astype(float) / 32768
            notes, _ = _notes(audio[:, None], 24000, (9, "minor"), "above", 96)
            self.assertEqual(len(notes), expected)

    def test_incomplete(self):
        with self.assertRaises(ValueError):
            delivery_files(
                {"harmony_requested": OPTIONS, "input_backups": {"vocal": "a"}}
            )
        self.assertEqual(delivery_files({}), {})


@unittest.skipUnless(
    shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg required"
)
class Delivery(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(
            patch.dict(os.environ, HOME=str(self.root), LGMS_AUDIO_ROOT=str(self.root))
        )
        t = np.arange(72000) / 24000
        for name, freq in (("Bed", 1230), ("Lead", 220)):
            wavfile.write(
                self.root / (name + ".wav"),
                24000,
                (3100 * np.sin(2 * np.pi * freq * t)).astype(np.int16),
            )
        self.before = {p: jobs.digest(p) for p in self.root.glob("*.wav")}

    def test_worker(self):
        args = {"source": "Bed.wav", "vocal": "Lead.wav", "harmony": OPTIONS.copy()}
        job = jobs.enqueue_production(**args)["job"]
        self.assertEqual(jobs.enqueue_production(**args)["job"], job)
        args["harmony"]["direction"] = "below"
        different = jobs.enqueue_production(**args)["job"]
        self.assertNotEqual(different, job)
        jobs.control_review(different, "cancel")
        self.assertTrue(jobs.worker())
        status = jobs.review_status(job)
        self.assertEqual(status["state"], "complete", status)
        result = jobs.review_result(job)
        folder = Path(status["folder"])
        summary = result["harmony_preview"]
        self.assertEqual(summary["direction"], "above")
        self.assertEqual(summary["status"], "preview")
        self.assertFalse(summary["applied_to_mix"])
        report = json.loads((folder / "Production.json").read_text())
        self.assertNotIn("Harmony/", report["delivery"]["retained"])
        page = (folder / "Report.html").read_text()
        self.assertIn("Harmony/Harmony.mid", page)
        self.assertNotIn(str(self.root), page)
        group = {k for k in report["delivery"]["files"] if k.startswith("Harmony/")}
        self.assertEqual(len(group), 7)
        self.assertEqual(
            group, {"Harmony/" + p.name for p in (folder / "Harmony").iterdir()}
        )
        for p, sha in self.before.items():
            self.assertEqual(jobs.digest(p), sha)
        copied = shutil.copytree(folder, self.root / "Copy")
        receipt = verify_delivery(str(copied), result["delivery"]["manifest_sha256"])
        self.assertIn("Harmony/Layered.wav", receipt["alternatives"])
        with patch("listening.secrets.randbelow", return_value=1):
            trial = listening.vocal_edit_comparison(job, "harmony")["trial"]
        pending = listening.listening_history()[0]
        self.assertTrue(pending["synthetic_guide"])
        self.assertNotIn("mapping", pending)
        self.assertNotIn("harmony_direction", pending)
        answer = listening.blind_choice(trial, "A", "synthetic fixture only")
        self.assertEqual(answer["vocal_choice"], "harmony")
        self.assertEqual(answer["harmony_direction"], "above")
        self.assertFalse(answer["release_approved"])
        with self.assertRaises(ValueError):
            listening.enqueue_vocal_choice(trial)
        for path in (folder, copied):
            (path / "Harmony/Harmony.mid").write_bytes(b"altered")
        with self.assertRaisesRegex(ValueError, "checksum mismatch"):
            jobs.review_result(job)
        with self.assertRaisesRegex(ValueError, "checksum mismatch"):
            verify_delivery(str(copied))

    def test_direct_skip(self):
        # A natural is outside the specified B major scale.
        result = production_pass(
            "Bed.wav", vocal="Lead.wav", harmony={"key": "B major", "bpm": 94}
        )
        self.assertEqual(result["harmony_preview"]["status"], "skipped")
        self.assertFalse((Path(result["folder"]) / "Harmony").exists())
        self.assertNotIn("Harmony/Layered.wav", result["delivery"]["alternatives"])
        self.assertIn("No stable in-key notes", Path(result["report"]).read_text())


@unittest.skipUnless(
    shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg required"
)
class Transport(unittest.IsolatedAsyncioTestCase):
    async def test_enqueue(self):
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client

        from desktop import package

        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(
            patch.dict(os.environ, HOME=str(root), LGMS_AUDIO_ROOT=str(root))
        )
        for name, f in (("Lead", 220), ("Bed", 480)):
            x = np.sin(2 * np.pi * f * np.arange(72000) / 24000)
            wavfile.write(root / (name + ".wav"), 24000, (x * 2000).astype(np.int16))
        _, config = package(root, "lgms-studio-mac")
        async with (
            stdio_client(StdioServerParameters(**config)) as streams,
            ClientSession(*streams) as client,
        ):
            await client.initialize()
            reply = await client.call_tool(
                "enqueue_production",
                {"source": "Bed.wav", "vocal": "Lead.wav", "harmony": OPTIONS},
            )
            self.assertFalse(reply.isError, reply.content)
            job = (reply.structuredContent or json.loads(reply.content[0].text))["job"]
        with jobs.database() as db:
            row = jobs.get(db, job)
        self.assertEqual(jobs.production_spec(row)["harmony"], OPTIONS)
        self.assertEqual(row["state"], "queued")
