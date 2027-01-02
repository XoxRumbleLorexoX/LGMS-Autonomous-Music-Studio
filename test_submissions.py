import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
from scipy.io import wavfile

import jobs
import submissions
from room_session import prepare_room_session


class Retry(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(
            patch.dict(os.environ, HOME=str(self.root), LGMS_AUDIO_ROOT=str(self.root))
        )
        wavfile.write(
            self.root / "input.wav",
            24000,
            np.random.default_rng(5).integers(-5000, 5000, 48000, np.int16),
        )
        self.enterContext(
            patch(
                "jobs.inspect_audio",
                return_value={
                    "format": "wav",
                    "rate": 24000,
                    "frames": 48000,
                    "channels": 1,
                },
            )
        )

    def test_terminal_and_conflict(self):
        key = "lost-response"
        self.assertFalse(submissions.submission_status(key)["found"])
        first = jobs.enqueue_production("input.wav", request_id=key)
        job = first["job"]
        jobs.control_review(job, "cancel")
        jobs.stop_reviews()
        (self.root / "input.wav").rename(self.root / "moved.wav")
        again = jobs.enqueue_production("input.wav", request_id=key)
        self.assertEqual(again, {"job": job, "existing": True, "state": "cancelled"})
        self.assertEqual(submissions.submission_status(key)["state"], "cancelled")
        with self.assertRaisesRegex(ValueError, "different instructions"):
            jobs.enqueue_production("input.wav", request_id=key, target_lufs=-18)
        with self.assertRaisesRegex(ValueError, "different instructions"):
            jobs.enqueue_review("input.wav", request_id=key)
        with self.assertRaisesRegex(ValueError, "stopped"):
            jobs.enqueue_production("input.wav", request_id="fresh")

    def test_join_and_rollback(self):
        first = jobs.enqueue_review("input.wav")
        self.assertEqual(
            jobs.enqueue_review("input.wav", request_id="join")["job"], first["job"]
        )
        jobs.control_review(first["job"], "cancel")
        again = jobs.enqueue_review("input.wav", request_id="join")
        self.assertEqual(again["job"], first["job"])
        with (
            patch.object(
                submissions, "remember", side_effect=ValueError("failed receipt")
            ),
            self.assertRaisesRegex(ValueError, "failed receipt"),
        ):
            jobs.enqueue_review("input.wav", request_id="new")
        self.assertFalse(submissions.submission_status("new")["found"])
        with jobs.database() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM jobs").fetchone()[0], 1)
        second = jobs.enqueue_review("input.wav", request_id="new")
        self.assertNotEqual(second["job"], first["job"])

    def test_invalid(self):
        for key in ("../bad", "a" * 129, "a/b", " "):
            with self.assertRaises(ValueError):
                jobs.enqueue_review("input.wav", request_id=key)
        with self.assertRaisesRegex(ValueError, "queued room"):
            prepare_room_session("input.wav", request_id="new")

    def test_room_concurrent(self):
        args = {
            "source": "input.wav",
            "request_id": "room123",
            "queue_production": True,
        }
        with (
            submissions.submission("prepare_room_session", args),
            self.assertRaisesRegex(ValueError, "in progress"),
        ):
            prepare_room_session(**args)
        first = prepare_room_session(**args)
        jobs.control_review(first["production"]["job"], "cancel")
        with patch("room_session._prepare", side_effect=AssertionError):
            again = prepare_room_session(**args)
        self.assertEqual(again["production"]["state"], "cancelled")
        self.assertEqual(again["report_sha256"], first["report_sha256"])
        self.assertEqual(len(list(self.root.glob("LGMS-RoomSession-*"))), 1)
        with self.assertRaisesRegex(ValueError, "different instructions"):
            prepare_room_session(**args, decay_s=2)

    @unittest.skipUnless(shutil.which("ffprobe"), "requires ffprobe")
    def test_restart(self):
        key = "restart"
        first = jobs.enqueue_production("input.wav", request_id=key)
        with jobs.database() as db:
            jobs.mark(db, first["job"], "complete", "fixture")
        raw = subprocess.check_output(
            [
                sys.executable,
                "-c",
                'import jobs,json;print(json.dumps(jobs.enqueue_production("input.wav",request_id="restart")))',
            ],
            cwd=Path(jobs.__file__).parent,
            timeout=40,
        )
        self.assertEqual(
            json.loads(raw),
            {"job": first["job"], "state": "complete", "existing": True},
        )
