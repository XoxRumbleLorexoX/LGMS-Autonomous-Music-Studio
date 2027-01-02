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
import room_session as rooms
from bounce import digest


class Sessions(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(
            patch.dict(os.environ, HOME=str(self.root), LGMS_AUDIO_ROOT=str(self.root))
        )
        for name, i in (("Take", 77), ("Bed", 17)):
            data = np.random.default_rng(i).integers(-4500, 4500, 96000, dtype=np.int16)
            wavfile.write(self.root / (name + ".wav"), 24000, data)
        self.source = self.root / "Take.wav"
        self.original = digest(self.source)

    def test_dry(self):
        result = rooms.prepare_room_session("Take.wav", "Bed.wav")
        self.assertEqual(result["selected"], "dry")
        self.assertNotIn("production", result)
        report = json.loads(Path(result["report"]).read_text())
        self.assertEqual(result["report_sha256"], digest(Path(result["report"])))
        self.assertEqual(digest(Path(report["backups"]["source"])), self.original)
        session = json.loads(Path(result["session"]).read_text())
        self.assertTrue(session["tracks"][2]["controls"]["mute"])
        self.assertEqual(result["return_track"], 3)
        self.assertIsNone(report["guard"])
        self.assertEqual(digest(self.source), self.original)

    def test_missing_measurement(self):
        with (
            patch.object(rooms, "_policy", return_value={"recommendation": "room"}),
            patch.object(rooms, "loudness", side_effect=ValueError("unknown")),
        ):
            result = rooms.prepare_room_session("Take.wav")
        report = json.loads(Path(result["report"]).read_text())
        self.assertEqual(report["guard"]["status"], "unverified")
        self.assertEqual(result["selected"], "dry")
        self.assertFalse(result["release_approved"])

    def test_geometry(self):
        with self.assertRaises(ValueError):
            rooms.prepare_room_session("Take.wav", "Take.wav")
        wavfile.write(self.root / "Bed.wav", 24000, np.zeros(50000, np.int16))
        with self.assertRaises(ValueError):
            rooms.prepare_room_session("Take.wav", "Bed.wav")

    @unittest.skipUnless(
        shutil.which("ffmpeg") and shutil.which("ffprobe"), "Requires FFmpeg"
    )
    def test_worker(self):
        with patch.object(
            rooms, "_policy", return_value={"recommendation": "room"}
        ) as policy:
            result = rooms.prepare_room_session(
                "Take.wav", "Bed.wav", queue_production=True
            )
        self.assertEqual(len(policy.call_args.kwargs["exclude"]), 2)
        report = json.loads(Path(result["report"]).read_text())
        self.assertEqual(result["selected"], "room", report["guard"])
        levels = report["guard"]["previews"]
        self.assertLessEqual(abs(levels["A"]["lufs"] - levels["B"]["lufs"]), 0.2)
        job = result["production"]["job"]
        self.assertTrue(jobs.worker())
        self.assertEqual(
            jobs.review_status(job)["state"], "complete", jobs.review_status(job)
        )
        self.assertTrue(jobs.review_result(job)["report"])
        self.assertEqual(digest(self.source), self.original)

    @unittest.skipUnless(
        shutil.which("ffmpeg") and shutil.which("ffprobe"), "Requires FFmpeg"
    )
    def test_high_peak(self):
        wavfile.write(
            self.source,
            24000,
            np.random.default_rng(51).integers(-30000, 30000, 96000, dtype=np.int16),
        )
        with patch.object(rooms, "_policy", return_value={"recommendation": "room"}):
            result = rooms.prepare_room_session("Take.wav")
        report = json.loads(Path(result["report"]).read_text())
        self.assertEqual(result["selected"], "dry")
        self.assertIn("Unmatched room mix exceeds -1 dBTP", report["guard"]["reasons"])
        self.assertEqual(result["session"], report["dry"]["session"])
