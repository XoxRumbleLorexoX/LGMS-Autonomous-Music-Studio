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

    def test_queue_rejects_changed_preparation(self):
        from room_delivery import copy_room

        result = rooms.prepare_room_session("Take.wav", queue_production=True)
        with jobs.database() as db:
            row = jobs.get(db, result["production"]["job"])
        spec = jobs.production_spec(row)
        report = Path(result["report"])
        saved = report.read_bytes()
        report.write_text("{}")
        with self.assertRaisesRegex(ValueError, "preparation report"):
            copy_room(self.root, spec["room_origin"], spec["stem_bundle"])
        report.write_bytes(saved)
        (report.parent / "source.wav").write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "asset changed"):
            copy_room(self.root, spec["room_origin"], spec["stem_bundle"])
        self.assertEqual(digest(self.source), self.original)

    def test_geometry(self):
        with self.assertRaises(ValueError):
            rooms.prepare_room_session("Take.wav", "Take.wav")
        wavfile.write(self.root / "Bed.wav", 24000, np.zeros(50000, np.int16))
        with self.assertRaises(ValueError):
            rooms.prepare_room_session("Take.wav", "Bed.wav")

    @unittest.skipUnless(
        shutil.which("ffmpeg") and shutil.which("ffprobe"), "Requires FFmpeg"
    )
    def test_dry_checkpoint(self):
        import subprocess
        import sys

        from delivery_inventory import verify_delivery
        from test_recovery import CRASH

        impulse = self.root / "Space.wav"
        wavfile.write(
            impulse, 24000, np.array([15000, 0, 0, -4000, 128], dtype=np.int16)
        )
        original_impulse = digest(impulse)
        result = rooms.prepare_room_session(
            "Take.wav", impulse="Space.wav", queue_production=True
        )
        impulse.rename(self.root / "Offline.wav")
        job = result["production"]["job"]
        with jobs.database() as db:
            db.execute("UPDATE jobs SET attempts=1 WHERE id=?", (job,))
            jobs.mark(db, job, "running", "preflight")
        run = subprocess.run(
            [sys.executable, "-c", CRASH, job, ""],
            cwd=Path(jobs.__file__).parent,
            start_new_session=True,
            timeout=120,
            check=False,
        )
        self.assertEqual(run.returncode, 79)
        snapshot = jobs.review_status(job)
        self.assertEqual(snapshot["stage"], "master_checkpoint")
        first = Path(snapshot["folder"])
        self.assertTrue(jobs.worker())
        status = jobs.review_status(job)
        self.assertEqual(status["state"], "complete", status)
        self.assertEqual(status["attempts"], 2)
        self.assertTrue(jobs.review_result(job)["recovered_from_master"])
        second = Path(status["folder"])
        self.assertNotEqual(first, second)
        for folder in (first, second):
            self.assertEqual(digest(folder / "Room/source.wav"), self.original)
        receipt = verify_delivery(job=job)
        self.assertEqual(receipt["room"]["selected"], "dry")
        self.assertFalse((second / "Room/A.wav").exists())
        from input_copies import restore_inputs

        restored = restore_inputs(job, include_room=True)
        self.assertTrue(restored["worker_hash_checked"])
        self.assertEqual(set(restored["room_files"]), {"source", "impulse"})
        self.assertEqual(
            digest(Path(restored["room_files"]["impulse"])), original_impulse
        )
        self.assertFalse(impulse.exists())
        self.assertEqual(digest(Path(restored["room_files"]["source"])), self.original)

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
        from change_history import production_history
        from delivery_inventory import verify_delivery

        receipt = verify_delivery(job=job)
        original = Path(receipt["manifest"]).parent
        dest = original.rename(self.root / "Moved")
        history = production_history(job=job, folder=str(dest))
        self.assertEqual(history["runs"][0]["room"]["selected"], "room")
        self.assertEqual(receipt["room"]["hashes"]["source"], self.original)
        self.assertEqual(digest(dest / "Room" / "source.wav"), self.original)
        html = (dest / "Report.html").read_text()
        self.assertIn("Room/A.wav", html)
        self.assertNotIn(str(self.root), json.dumps(history["runs"][0]["room"]))
        from input_copies import restore_inputs
        from stem_session import verify_stem_session

        external = {
            "delivery_folder": "Moved",
            "expected_sha256": receipt["manifest_sha256"],
            "include_room": True,
            "include_session": True,
        }
        with patch("jobs.database", side_effect=AssertionError("unavailable")):
            restored = restore_inputs(**external)
        self.assertFalse(restored["worker_hash_checked"])
        self.assertEqual(set(restored["room_files"]), {"source", "backing", "A", "B"})
        for role, path in restored["room_files"].items():
            prior = dest / "Room" / (role + ".wav")
            self.assertFalse(prior.samefile(path))
            self.assertEqual(digest(Path(path)), digest(prior))
        replay = verify_stem_session(restored["session"], restored["session_sha256"])
        self.assertEqual(replay["maximum_sample_error"], 0)
        self.assertEqual(restored["room"]["selected"], "room")
        (dest / "Room" / "B.wav").write_bytes(b"altered")
        with self.assertRaises(ValueError):
            restore_inputs(**external)
        self.assertEqual(len(list(self.root.glob("LGMS-Restored-*"))), 1)
        with self.assertRaises(ValueError):
            verify_delivery(job=job, folder=str(dest))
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
