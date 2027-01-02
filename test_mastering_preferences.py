"""Synthetic signals and simulated choices in a disposable database only."""
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

import jobs
import listening
from bounce import master_bounce
from engineering import loudness
from test_peak_control import write24


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "Media tools required")
class PersonalMasters(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.dict(os.environ, HOME=str(self.root), LGMS_AUDIO_ROOT=str(self.root)))
        jobs.save_preference("style", "Fixture")

    def signal(self, i):
        rate = 24000
        path = self.root / f"tone-{i}.wav"
        x = 0.08 * np.sin(np.arange(rate * 4) * 2 * np.pi * (440 + 20 * i) / rate)
        x[rate] = 0.45
        write24(path, x[:, None], rate)
        before = loudness(str(path))
        return str(path), before["lufs"] - before["dbtp"] + 0.5

    def vote(self, job, order):
        with patch("listening.secrets.randbelow", return_value=order):
            pair = listening.mastering_comparison(job, 1)
        self.assertNotIn("mastering_choice", pair)
        vote = listening.blind_choice(pair["trial"], "AB"[order], "simulated")
        self.assertEqual(vote["mastering_choice"], "premaster")
        self.assertFalse(vote["release_approved"])
        return vote

    def test_decisions_and_personal_hold(self):
        for i in range(3):
            job = jobs.enqueue_review(*self.signal(i))["job"]
            self.assertTrue(jobs.worker())
            vote = self.vote(job, i % 2)
            self.assertTrue(vote["learning_eligible"])
        duplicate = self.vote(job, 1)
        pattern = listening.mastering_preferences("linked peaks", " FIXTURE ")
        self.assertEqual(pattern["counts"]["premaster"], 3)
        self.assertEqual(pattern["repeated"], 1)
        self.assertEqual(pattern["recommendation"], "premaster")
        self.assertFalse(listening.mastering_preferences("loudnorm")["trial_ids"])
        self.assertFalse(listening.mastering_preferences("linked peaks", "other")["trial_ids"])
        path, target = self.signal(3)
        ordinary = master_bounce(path, "normal.wav", target)
        self.assertEqual(ordinary["decision"], "mastered")
        custom = master_bounce(path, "custom.wav", target, learn_mastering=True)
        self.assertTrue(custom["personal_hold"])
        self.assertEqual(custom["decision"], "held")
        self.assertFalse((self.root / "custom.wav").exists())
        record = json.loads((Path(custom["review"]["folder"]) / "Review.json").read_text())
        self.assertEqual(record["mastering_preferences"], pattern)
        self.assertTrue(record["personal_hold"])
        with jobs.database() as db:
            db.execute("UPDATE listening SET choice='A' WHERE id=?", (duplicate["trial"],))
            db.execute("DELETE FROM preference_receipts WHERE trial=?", (vote["trial"],))
        pattern = listening.mastering_preferences("linked peaks")
        self.assertEqual(pattern["unverified"], 2)
        self.assertIsNone(pattern["recommendation"])

    def test_frozen_production_hold_and_retry(self):
        for i in range(3):
            job = jobs.enqueue_review(*self.signal(i))["job"]
            self.assertTrue(jobs.worker())
            self.vote(job, i % 2)
        path, target = self.signal(3)
        args = dict(source=path, target_lufs=target, request_id="freeze-1")
        job = jobs.enqueue_production(**args, learn_mastering=True)["job"]
        jobs.save_preference("style", "different")
        with patch("listening.mastering_preferences", side_effect=AssertionError("replayed")):
            retry = jobs.enqueue_production(**args, learn_mastering=True)
            self.assertEqual(retry["job"], job)
            with self.assertRaisesRegex(ValueError, "different instructions"):
                jobs.enqueue_production(**args)
        self.assertTrue(jobs.worker())
        result = jobs.review_result(job)
        self.assertTrue(result["personal_hold"])
        self.assertEqual(result["mastering_preferences"]["style"], "fixture")
        self.assertEqual(result["technical_status"], "review")
        self.assertEqual(result["selected_file"], "Premaster.wav")
        self.assertEqual(Path(result["retained"]).name, "Premaster.wav")
        self.assertIn("Personal mastering preferences", Path(result["report"]).read_text())
        self.assertIsNone(result["delivery"]["candidate"])
        self.assertFalse(result["release_approved"])
        from delivery_inventory import verify_delivery
        self.assertEqual(verify_delivery(job=job)["retained"], "Review/Premaster.wav")

    def test_no_policy_evidence_for_gain(self):
        from production import production_pass

        path, _ = self.signal(0)
        target = loudness(path)["lufs"] + 1
        result = production_pass(path, target_lufs=target, learn_mastering=True)
        review = json.loads((Path(result["folder"]) / "Review/Review.json").read_text())
        self.assertEqual(review["trials"][0]["method"], "gain")
        self.assertNotIn("mastering_preferences", review)
        self.assertFalse(result["personal_hold"])

    def test_modified_manifest_blocks_choice(self):
        job = jobs.enqueue_review(*self.signal(0))["job"]
        self.assertTrue(jobs.worker())
        pair = listening.mastering_comparison(job, 1)
        with jobs.database() as db:
            root = jobs.review_dir(jobs.get(db, job))
        with (root / "Review.json").open("a") as stream:
            stream.write(" ")
        with self.assertRaisesRegex(ValueError, "Mastering record"):
            listening.blind_choice(pair["trial"], "tie")

    def test_no_inferred_winner(self):
        rows = []
        for i, choice in enumerate(("A", "B", "tie", "neither")):
            context = {"style": "test", "processor": "linked peaks", "eligible": True,
                       "inputs": [str(i)], "expected": [str(i), "trial"]}
            evidence = {"mastering_trial": context, "order": [0, 1], "sha": context["expected"]}
            rows.append(dict(id=i, choice=choice, evidence=json.dumps(evidence)))
        summary = listening._pattern(rows, "test", processor="linked peaks", mastering=True)
        self.assertEqual(summary["counts"], dict(premaster=1, render=1, tie=1, neither=1))
        self.assertIsNone(summary["recommendation"])
