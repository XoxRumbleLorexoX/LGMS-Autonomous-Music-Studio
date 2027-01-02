"""Synthetic, isolated listener decisions. No real preference or acceptance claims."""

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


@unittest.skipUnless(
    shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg needed"
)
class Choice(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(
            patch.dict(os.environ, HOME=str(self.root), LGMS_AUDIO_ROOT=str(self.root))
        )
        t = np.arange(8 * 16000) / 16000
        for name, x in (
            ("mix", np.sin(2 * np.pi * 440 * t) * np.where(t > 4.1, 3600, 1200)),
            ("voice", np.sin(2 * np.pi * 1100 * t) * 900),
        ):
            wavfile.write(self.root / (name + ".wav"), 16000, x.astype(np.int16))

    def run_pass(self, vocal):
        job = jobs.enqueue_production("mix.wav", vocal=vocal)["job"]
        self.assertTrue(jobs.worker())
        result = jobs.review_result(job)
        source = Path(result["retained"])
        saved = source.read_bytes()
        with patch("listening.secrets.randbelow", return_value=1):
            trial = listening.transition_comparison(job)
        self.assertNotIn("mapping", trial)
        key = trial["trial"]
        with self.assertRaisesRegex(ValueError, "explicit listener"):
            listening.enqueue_transition_choice(key)
        vote = listening.blind_choice(key, "A", "fixture")
        self.assertEqual(vote["transition_choice"], "adjusted")
        queued = listening.enqueue_transition_choice(key)
        child = queued["job"]
        self.assertNotEqual(child, job)
        self.assertTrue(jobs.worker())
        state = jobs.review_status(child)
        self.assertEqual(state["state"], "complete", state)
        details = jobs.review_result(child)
        page = Path(details["report"]).read_text()
        self.assertIn("Listener-selected automation", page)
        origin = details["transition_revision"]
        self.assertEqual(origin["trial"], key)
        self.assertEqual(
            details["input_backups"]["source"],
            result["transition_preview"]["alternative_sha256"],
        )
        self.assertEqual(
            details["revision_check"]["comparison"]["source_sha256"],
            jobs.digest(source),
        )
        self.assertEqual(source.read_bytes(), saved)
        self.assertFalse(details["release_approved"])
        self.assertEqual(listening.enqueue_transition_choice(key)["job"], child)
        self.assertEqual(len(jobs.review_status()["jobs"]), 2)
        receipt = verify_delivery(job=child)
        self.assertEqual(receipt["previous_premaster"], "Revision/ParentPremaster.wav")
        self.assertEqual(
            receipt["premaster_sha256"],
            jobs.digest(Path(state["folder"]) / receipt["premaster"]),
        )
        self.assertEqual(
            receipt["retained"] == "Revision/Parent.wav",
            details["revision_check"]["keep_parent"],
        )
        self.assertNotIn("mapping", listening.transition_comparison(child))
        with jobs.database() as db:
            db.execute("UPDATE listening SET choice='B' WHERE id=?", (key,))
        with self.assertRaisesRegex(ValueError, "changed transition"):
            listening.enqueue_transition_choice(key)
        with self.assertRaisesRegex(ValueError, "decision changed since submission"):
            jobs.review_result(child)
        return details

    def test_duplicate_after_cancel(self):
        source = self.root / "mix.wav"
        first = jobs._enqueue(source, "pass:transition:fixture", -16)
        jobs.control_review(first["job"], "cancel")
        second = jobs._enqueue(source, "pass:transition:fixture", -16)
        self.assertEqual(second, {"existing": True, "job": first["job"]})
        self.assertEqual(jobs.review_status(second["job"])["state"], "cancelled")

    def test_nonwinning_choices(self):
        for choice in ("A", "tie", "neither"):
            key = "fixture-" + choice
            evidence = json.dumps(
                {
                    "order": [0, 1],
                    "folder": "fixture",
                    "before": [{}, {}],
                    "levels": {},
                    "transition_job": "example",
                }
            )
            with jobs.database() as db:
                db.execute(
                    "INSERT INTO listening(id,evidence,created) VALUES(?,?,1)",
                    (key, evidence),
                )
            vote = listening._record_choice(key, choice, "fixture", evidence)
            self.assertEqual(
                vote["transition_choice"], "original" if choice == "A" else choice
            )
            with self.assertRaisesRegex(
                ValueError, "original balance|explicit listener"
            ):
                listening.enqueue_transition_choice(key)
        self.assertFalse(jobs.review_status()["jobs"])

    def test_regression_rolls_back(self):
        from revision_guard import backup_parent, render_guard

        parent = self.root / "mix.wav"
        (self.root / "Review").mkdir()
        local = self.root / "Review" / "Candidate.wav"
        rate, a = wavfile.read(parent)
        wavfile.write(local, rate, -a)
        origin = {"parent_mix": str(parent), "parent_sha256": jobs.digest(parent)}
        previous = backup_parent(self.root, origin)
        report = {
            "preferences": {"transition_revision": origin},
            "technical_status": "pass",
            "priorities": [],
            "selected_sha256": jobs.digest(local),
            "retained": str(local),
        }
        render_guard(self.root, report, lambda stage: None)
        self.assertTrue(report["revision_check"]["keep_parent"])
        self.assertEqual(report["retained"], str(previous))
        self.assertEqual(previous.read_bytes(), parent.read_bytes())

    def test_mix(self):
        self.run_pass("")

    def test_backing(self):
        details = self.run_pass("voice.wav")
        self.assertEqual(
            details["input_backups"]["vocal"], jobs.digest(self.root / "voice.wav")
        )
        self.assertIn("previous_stem_session", details["delivery"])
