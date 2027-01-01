import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
from scipy.io import wavfile

from production import _levels, _vocal_mix, production_pass


class Production(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        env = patch.dict(os.environ, HOME=temp.name, LGMS_AUDIO_ROOT=temp.name)
        env.start()
        self.addCleanup(env.stop)
        self.rate = 24000
        t = np.arange(self.rate * 5) / self.rate
        self.x = 0.12 * np.sin(2 * np.pi * 1400 * t)
        self.y = 0.05 * np.sin(2 * np.pi * 1650 * t)
        self.y[: self.rate] = 0
        for name, x in (
            ("back", self.x),
            ("voice", self.y),
            ("ref", self.x + 0.2 * np.sin(2 * np.pi * 120 * t)),
        ):
            wavfile.write(
                self.root / (name + ".wav"), self.rate, (x * 32767).astype("int16")
            )

    def test_adaptive(self):
        out, report = _vocal_mix(
            np.column_stack((self.x, self.x)), self.y[:, None], self.rate
        )
        self.assertEqual(out.shape, (len(self.x), 2))
        np.testing.assert_allclose(out[:500, 0], self.x[:500], atol=1e-6)
        self.assertGreater(report["maximum_backing_reduction_db"], 0)
        self.assertLessEqual(report["maximum_backing_reduction_db"], 2.5)
        phase = _levels(np.column_stack((self.x, -self.x)), self.rate)
        self.assertLess(phase["sections"][0]["mono_change_db"], -6)

    def test_alignment(self):
        wavfile.write(
            self.root / "short.wav", self.rate, (self.x[:-1] * 32767).astype("int16")
        )
        with self.assertRaisesRegex(ValueError, "aligned"):
            production_pass("back.wav", vocal="short.wav")
        self.assertFalse(list(self.root.glob("LGMS-Pass-*")))

    @unittest.skipUnless(
        shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg required"
    )
    def test_end_to_end(self):
        initial = {p: p.read_bytes() for p in self.root.glob("*.wav")}
        result = production_pass("back.wav", "ref.wav", "voice.wav")
        folder = Path(result["folder"])
        data = json.loads((folder / "Production.json").read_text())
        self.assertEqual(
            set(data["checks"]),
            {
                "Quiet.wav",
                "Mono.wav",
                "SmallSpeaker.wav",
                "VocalMix.wav",
                "Lead.wav",
                "Backing.wav",
            },
        )
        self.assertFalse(data["release_approved"])
        self.assertTrue(Path(result["selected"]).is_file())
        self.assertIn("presence", data["reference_delta_db"])
        lead, bed, mix = [
            wavfile.read(folder / (name + ".wav"))[1].astype(float) / 2147483648
            for name in ("Lead", "Backing", "VocalMix")
        ]
        np.testing.assert_allclose(lead + bed, mix, atol=2e-7)
        self.assertAlmostEqual(data["deess"]["peak_cut_db"], 0, places=3)
        self.assertEqual(initial, {p: p.read_bytes() for p in initial})

    @unittest.skipUnless(
        shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg required"
    )
    def test_worker(self):
        import jobs

        jobs.save_preference("style", "acoustic")
        inputs = {"source": "back.wav", "reference": "ref.wav", "vocal": "voice.wav"}
        job = jobs.enqueue_production(**inputs)["job"]
        self.assertTrue(jobs.enqueue_production(**inputs)["existing"])
        jobs.save_preference("style", "live")
        self.assertTrue(jobs.worker())
        status = jobs.review_status(job)
        self.assertEqual(status["state"], "complete", status)
        self.assertEqual(status["kind"], "production")
        self.assertIn("vocal_balance", [s["stage"] for s in status["history"]])
        self.assertFalse(jobs.review_result(job)["release_approved"])
        root = Path(status["folder"])
        manifest = json.loads((root / "Production.json").read_text())
        self.assertEqual(manifest["preferences"]["style"], "acoustic")
        (root / "Mono.wav").write_bytes(b"edited")
        with self.assertRaisesRegex(ValueError, "Playback"):
            jobs.review_result(job)
        with jobs.database() as db:
            jobs.mark(db, job, "running", "production_manifest")
        self.assertFalse(jobs.worker())
        self.assertEqual(jobs.review_status(job)["state"], "interrupted")

    @unittest.skipUnless(shutil.which("ffprobe"), "FFprobe required")
    def test_changed_vocal(self):
        import jobs

        job = jobs.enqueue_production("back.wav", vocal="voice.wav")["job"]
        (self.root / "voice.wav").write_bytes(b"edited")
        self.assertTrue(jobs.worker())
        self.assertEqual(jobs.review_status(job)["state"], "failed")
        self.assertFalse(list(self.root.glob("LGMS-Pass-*")))
