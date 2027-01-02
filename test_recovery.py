"""Crash a disposable child immediately after the durable mastering checkpoint."""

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
import listening

CRASH = """
import os,sys
import jobs,production,selection
if sys.argv[2]:
    evaluate=selection.evaluate
    def hold_first(source,path,report):
        decision=evaluate(source,path,report)
        if path.name=="trial1.wav":
            decision.update(promote=False,reasons=["fixture forces a second render"])
        return decision
    selection.evaluate=hold_first
def interrupt(folder,*args,**kwargs):
    (folder/"Mono.wav").write_bytes(b"incomplete")
    os._exit(79)
production.finish_delivery=interrupt
jobs.child(sys.argv[1],os.getppid())
"""


FINAL_CRASH = """
import os,sys,jobs,production
publish=production.publish_manifest
def interrupt(folder,report,save_hash):
    if sys.argv[2]=="before":
        def stop(sha):
            save_hash(sha)
            os._exit(79)
        publish(folder,report,stop)
    publish(folder,report,save_hash)
    os._exit(79)
production.publish_manifest=interrupt
jobs.child(sys.argv[1],os.getppid())
"""


@unittest.skipUnless(
    shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg required"
)
class Resume(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(
            patch.dict(os.environ, HOME=str(self.root), LGMS_AUDIO_ROOT=str(self.root))
        )
        t = np.arange(72000) / 24000
        for name, hz in (("back", 1250), ("voice", 1500), ("guide", 220)):
            wavfile.write(
                self.root / (name + ".wav"),
                24000,
                (np.sin(2 * np.pi * hz * t) * 3000).astype("int16"),
            )

    def crash(self, vocal="", reference="", guide="", harmony=None, **options):
        self.job = jobs.enqueue_production(
            "back.wav", vocal=vocal, reference=reference, guide=guide, harmony=harmony, **options
        )["job"]
        with jobs.database() as db:
            db.execute("UPDATE jobs SET attempts=1 WHERE id=?", (self.job,))
            jobs.mark(db, self.job, "running", "preflight")
        run = subprocess.run(
            [sys.executable, "-c", CRASH, self.job, vocal],
            cwd=Path(jobs.__file__).parent,
            start_new_session=True,
            timeout=120,
            check=False,
        )
        self.assertEqual(run.returncode, 79)
        snapshot = jobs.review_status(self.job)
        self.assertEqual(snapshot["stage"], "master_checkpoint")
        return Path(snapshot["folder"])

    def crash_at_final(self, mode):
        job = jobs.enqueue_production("back.wav")["job"]
        with jobs.database() as db:
            db.execute("UPDATE jobs SET attempts=1 WHERE id=?", (job,))
            jobs.mark(db, job, "running", "preflight")
        run = subprocess.run(
            [sys.executable, "-c", FINAL_CRASH, job, mode],
            cwd=Path(jobs.__file__).parent,
            start_new_session=True,
            timeout=150,
            check=False,
        )
        self.assertEqual(run.returncode, 79)
        status = jobs.review_status(job)
        self.assertEqual(status["stage"], "production_manifest")
        self.assertTrue(status["recorded_manifest_sha256"])
        return (
            job,
            Path(status["folder"]) / "Production.json",
            status["recorded_manifest_sha256"],
        )

    def test_exit_after_publication(self):
        job, path, sha = self.crash_at_final("after")
        self.assertEqual(jobs.digest(path), sha)
        self.assertFalse(jobs.worker())
        self.assertEqual(jobs.review_status(job)["attempts"], 1)
        self.assertEqual(jobs.review_result(job)["delivery"]["manifest_sha256"], sha)
        self.assertEqual(
            sum(h["stage"] == "master" for h in jobs.review_status(job)["history"]), 1
        )
        with jobs.database() as db:
            row = jobs.get(db, job)
            self.assertIsNone(
                db.execute(
                    "SELECT * FROM delivery_checkpoints WHERE job=?", (job,)
                ).fetchone()
            )
        alias = path.parent / "alias.json"
        os.link(path, alias)
        with self.assertRaisesRegex(ValueError, "Incomplete production"):
            jobs.review_result(job)
        alias.unlink()
        path.write_bytes(path.read_bytes() + b" ")
        with self.assertRaisesRegex(ValueError, "worker record"):
            jobs.review_result(job)
        with jobs.database() as db:
            jobs.mark(db, job, "running", "production_manifest")
        with self.assertRaisesRegex(ValueError, "already recorded"):
            jobs._save_hash(row, jobs.digest(path))
        self.assertFalse(jobs.worker())
        self.assertEqual(jobs.review_status(job)["state"], "interrupted")
        self.assertEqual(jobs.review_status(job)["recorded_manifest_sha256"], sha)

    def test_exit_before_publication(self):
        job, path, sha = self.crash_at_final("before")
        self.assertFalse(path.exists())
        self.assertTrue(jobs.worker())
        status = jobs.review_status(job)
        self.assertEqual(status["state"], "complete", status["detail"])
        self.assertEqual(status["attempts"], 2)
        self.assertNotEqual(status["recorded_manifest_sha256"], sha)
        self.assertEqual(
            status["recorded_manifest_sha256"],
            jobs.digest(Path(status["folder"]) / "Production.json"),
        )
        self.assertTrue(jobs.review_result(job)["recovered_from_master"])
        self.assertFalse(path.exists())

    def test_recover_voice_and_pause(self):
        old = self.crash("voice.wav", guide="guide.wav")
        saved = {
            p.relative_to(old): jobs.digest(p) for p in old.rglob("*") if p.is_file()
        }
        jobs.control_review(self.job, "pause")
        self.assertFalse(jobs.worker())
        self.assertEqual(jobs.review_status(self.job)["state"], "paused")
        jobs.control_review(self.job, "resume")
        self.assertTrue(jobs.worker())
        status = jobs.review_status(self.job)
        self.assertEqual(status["state"], "complete", status)
        self.assertEqual(status["attempts"], 2)
        new = Path(status["folder"])
        self.assertNotEqual(old, new)
        self.assertEqual((old / "Mono.wav").read_bytes(), b"incomplete")
        for name, sha in saved.items():
            self.assertEqual(jobs.digest(old / name), sha)
            if name.name != "Mono.wav":
                self.assertEqual(jobs.digest(new / name), sha)
        result = jobs.review_result(self.job)
        self.assertTrue(result["recovered_from_master"])
        self.assertIn("replay_vocal", [x["stage"] for x in result["history"]])
        self.assertLessEqual(
            max(result["vocal_replay"]["maximum_sample_error"].values()), 2e-7
        )
        self.assertEqual(result["diagnosis"]["vocal_review"]["basis"], "guide")
        self.assertEqual(
            result["input_backups"]["guide"], jobs.digest(self.root / "guide.wav")
        )
        self.assertIn("Voiced entries", Path(result["report"]).read_text())
        self.assertEqual(len(result["trials"]), 2)
        self.assertTrue(result["earlier_previews"])
        self.assertIn("EarlierB.wav", Path(result["report"]).read_text())
        self.assertTrue((new / "Review" / "Earlier.wav").is_file())
        self.assertIn("Delivery resumed", Path(result["report"]).read_text())
        pair = listening.mastering_comparison(self.job, 1)
        self.assertTrue(Path(pair["player"]).is_file())
        self.assertNotIn("order", pair)
        with self.assertRaises(ValueError):
            listening.mastering_comparison(self.job, 3)
        stages = [event["stage"] for event in status["history"]]
        self.assertEqual(stages.count("master"), 1)
        self.assertIn("restored_master", stages)
        self.assertEqual(
            json.loads((new / "Production.json").read_text())["history"][-1]["stage"],
            "production_manifest",
        )
        with jobs.database() as db:
            self.assertFalse(
                db.execute("SELECT * FROM delivery_checkpoints").fetchall()
            )

    def test_recover_pitch_alternative(self):
        t = np.arange(72000) / 24000
        for name, hz, start in (("voice", 224, 0.62), ("guide", 220, 0.5)):
            phrase = np.where(
                (t >= start) & (t < start + 1.8), np.sin(2 * np.pi * hz * t) * 3000, 0
            )
            wavfile.write(self.root / (name + ".wav"), 24000, phrase.astype("int16"))
        old = self.crash(
            "voice.wav",
            guide="guide.wav",
            harmony={"key": "A minor", "bpm": 96, "direction": "above"},
        )
        self.assertFalse((old / "Pitch").exists())
        self.assertFalse((old / "Harmony").exists())
        self.assertTrue(jobs.worker())
        result = jobs.review_result(self.job)
        self.assertTrue(result["recovered_from_master"])
        alt = result["pitch_preview"]
        self.assertEqual(alt["status"], "preview")
        self.assertFalse(alt["applied_to_mix"])
        folder = Path(result["report"]).parent
        self.assertEqual(
            jobs.digest(folder / "Pitch/Alternative.wav"), alt["alternative_sha256"]
        )
        self.assertEqual(
            jobs.digest(old / "Lead.wav"), jobs.digest(folder / "Lead.wav")
        )
        steps = [x["stage"] for x in result["history"]]
        self.assertEqual(steps.count("vocal_harmony"), 1)
        self.assertEqual(result["harmony_preview"]["status"], "preview")
        self.assertEqual(result["harmony_preview"]["direction"], "above")
        self.assertIn("Harmony/Layered.wav", result["delivery"]["alternatives"])
        self.assertEqual(steps.count("pitch_alternative"), 1)
        self.assertEqual(steps.count("timing_alternative"), 1)
        for kind in ("pitch", "timing"):
            self.assertEqual(steps.count(kind + "_context"), 1)
            self.assertEqual(result[kind + "_preview"]["context"]["status"], "preview")
        timing = result["timing_preview"]
        self.assertEqual(timing["status"], "preview")
        self.assertEqual(timing["edits"][0]["after_ms"], 40)
        self.assertEqual(
            jobs.digest(folder / "Timing/Alternative.wav"), timing["alternative_sha256"]
        )
        self.assertEqual(steps.count("master"), 1)

    def test_recover_reference(self):
        old = self.crash(reference="voice.wav")
        self.assertFalse((old / "ReferenceComparison").exists())
        self.assertTrue(jobs.worker())
        result = jobs.review_result(self.job)
        self.assertTrue(result["recovered_from_master"])
        pair = result["reference_comparison"]
        self.assertEqual(pair["status"], "matched")
        self.assertEqual(
            pair["reference_sha256"], jobs.digest(old / "Inputs/reference.wav")
        )
        self.assertEqual(pair["retained_sha256"], jobs.digest(Path(result["retained"])))
        self.assertTrue(
            (Path(result["report"]).parent / "ReferenceComparison/B.wav").is_file()
        )
        stages = [event["stage"] for event in result["history"]]
        self.assertEqual(stages.count("reference_listening"), 1)
        self.assertEqual(stages.count("master"), 1)

    def test_recover_personal_hold(self):
        from test_peak_control import write24
        from engineering import loudness

        n = 24000
        tone = 0.08 * np.sin(np.arange(n * 4) * 2 * np.pi * 440 / n)
        tone[n] = 0.45
        write24(self.root / "back.wav", tone[:, None], n)
        meter = loudness("back.wav")
        target = meter["lufs"] - meter["dbtp"] + 0.5

        def fixture(processor, style):
            return dict(processor=processor, style=style, recommendation="premaster",
                        counts=dict(premaster=3, render=0, tie=0, neither=0),
                        trial_ids=["simulated-1", "simulated-2", "simulated-3"])

        with patch.object(listening, "mastering_preferences", side_effect=fixture):
            first = self.crash(learn_mastering=True, target_lufs=target)
        jobs.save_preference("style", "other")
        self.assertTrue(jobs.worker())
        result = jobs.review_result(self.job)
        self.assertTrue(result["recovered_from_master"])
        self.assertTrue(result["personal_hold"])
        self.assertEqual(result["selected_file"], "Premaster.wav")
        self.assertEqual(jobs.digest(first / "Review/Premaster.wav"), result["selected_sha256"])
        self.assertEqual(result["mastering_preferences"]["processor"], "linked peaks")

    def test_changed_preview(self):
        old = self.crash()
        (old / "Review/A.wav").write_bytes(b"altered")
        self.assertFalse(jobs.worker())
        self.assertEqual(jobs.review_status(self.job)["state"], "interrupted")
        self.assertFalse(old.with_name(old.name + "-recovered").exists())

    def test_stop_wins(self):
        old = self.crash()
        jobs.stop_reviews()
        self.assertFalse(jobs.worker())
        self.assertEqual(jobs.review_status(self.job)["state"], "cancelled")
        self.assertTrue(jobs.review_status()["emergency_stop"])
        self.assertFalse(old.with_name(old.name + "-recovered").exists())

    def test_no_second_retry(self):
        old = self.crash()
        with jobs.database() as db:
            db.execute("UPDATE jobs SET attempts=2 WHERE id=?", (self.job,))
        self.assertFalse(jobs.worker())
        self.assertEqual(jobs.review_status(self.job)["state"], "interrupted")
        self.assertTrue(old.exists())


class Manifest(unittest.TestCase):
    def test_atomic_and_exclusive(self):
        from production import publish_manifest

        with tempfile.TemporaryDirectory() as tmp:
            parent = Path(tmp)
            path = parent / "Production.json"
            with self.assertRaises(ValueError):
                publish_manifest(parent, {"invalid": float("nan")})
            self.assertFalse(path.exists())
            publish_manifest(parent, {"saved": 1})
            with self.assertRaises(FileExistsError):
                publish_manifest(parent, {"overwrite": 2})
            self.assertEqual(json.loads(path.read_text()), {"saved": 1})
