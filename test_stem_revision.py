"""Revision comparisons on disposable stereo stems only."""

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
from bounce import digest
from delivery_inventory import verify_delivery
from stem_session import mix_stems
from test_recovery import CRASH


@unittest.skipUnless(
    shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg required"
)
class Revision(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(
            patch.dict(os.environ, HOME=str(self.root), LGMS_AUDIO_ROOT=str(self.root))
        )
        t = np.arange(64000) / 16000
        for name, hz in (("Left", 220), ("Right", 440)):
            wavfile.write(
                self.root / (name + ".wav"),
                16000,
                (4400 * np.sin(2 * np.pi * hz * t)).astype(np.int16),
            )
        version = mix_stems(
            ["Left.wav", "Right.wav"],
            edits=[{"track": 1, "balance": -1}, {"track": 2, "balance": 1}],
        )
        self.parent = jobs.enqueue_production(version["session"])["job"]
        self.original = self.complete(self.parent)

    def complete(self, job):
        self.assertTrue(jobs.worker())
        status = jobs.review_status(job)
        self.assertEqual(status["state"], "complete", status)
        return jobs.review_result(job)

    def test_guard_chain(self):
        sha = digest(Path(self.original["retained"]))
        first = jobs.enqueue_stem_revision(self.parent, [{"track": 2, "mute": True}])[
            "job"
        ]
        result = self.complete(first)
        self.assertTrue(result["revision_check"]["keep_parent"])
        self.assertIn("new silent channel", result["revision_check"]["reasons"])
        self.assertEqual(digest(Path(result["retained"])), sha)
        self.assertEqual(result["delivery"]["retained"], "Revision/Parent.wav")
        self.assertIn(
            "Previous mix and stem revision", Path(result["report"]).read_text()
        )
        receipt = result["delivery"]
        folder = Path(result["report"]).parent
        clipped = receipt["listening_cues"][0]
        self.assertEqual(clipped["previews"], "Revision/")
        self.assertEqual(clipped["event"]["issue"], "brief channel dropout")
        self.assertEqual(clipped["event"]["channel"], 2)
        self.assertIn("Hear flagged changes", Path(result["report"]).read_text())
        for side in "AB":
            path = folder / clipped["files"][side]
            _, samples = wavfile.read(path)
            _, full = wavfile.read(folder / "Revision" / (side + ".wav"))
            np.testing.assert_array_equal(samples, full)
            self.assertEqual(bool(samples[:, 1].any()), side == "A")
        self.assertEqual(receipt["premaster"], "Revision/ParentPremaster.wav")
        self.assertEqual(receipt["trial_premaster"], "Review/Premaster.wav")
        baseline = (
            Path(self.original["report"]).parent
            / self.original["delivery"]["premaster"]
        )
        self.assertEqual(digest(folder / receipt["premaster"]), digest(baseline))
        self.assertEqual(receipt["premaster_sha256"], digest(baseline))
        self.assertEqual(receipt["stem_session"], "Revision/Editable/MixSession.json")
        self.assertEqual(
            receipt["stem_session_sha256"],
            self.original["delivery"]["stem_session_sha256"],
        )
        self.assertIn(
            'href="Revision/Editable/MixSession.json"',
            Path(result["report"]).read_text(),
        )
        attempted = json.loads((folder / receipt["trial_stem_session"]).read_text())
        self.assertTrue(attempted["tracks"][1]["controls"]["mute"])
        self.assertEqual(receipt["stem_replay_error"], 0)
        moved = self.root / "Portable"
        shutil.copytree(folder, moved)
        self.assertEqual(
            verify_delivery(str(moved), receipt["manifest_sha256"])["stem_session"],
            receipt["stem_session"],
        )
        from input_copies import restore_inputs
        from stem_export import export_session_stems

        with self.assertRaisesRegex(ValueError, "manifest changed"):
            restore_inputs(self.parent, str(moved), True)
        restored = restore_inputs(first, str(moved), True)
        self.assertEqual(
            restored["session_sha256"], receipt["previous_stem_session_sha256"]
        )
        self.assertFalse(
            json.loads(Path(restored["session"]).read_text())["tracks"][1]["controls"][
                "mute"
            ]
        )
        printed = export_session_stems(str(moved), receipt["manifest_sha256"])
        self.assertEqual(
            printed["session_sha256"], receipt["previous_stem_session_sha256"]
        )
        self.assertFalse(printed["tracks"][1]["muted"])
        manifest = moved / "Production.json"
        original = manifest.read_bytes()
        changed = json.loads(original)
        changed["preferences"]["stem_revision"]["edits"][0]["mute"] = False
        manifest.write_text(json.dumps(changed))
        with self.assertRaisesRegex(ValueError, "control edits"):
            verify_delivery(str(moved))
        manifest.write_bytes(original)
        changed = json.loads(original)
        changed["listening_cues"][0]["cue_frame"] += 1
        manifest.write_text(json.dumps(changed))
        with self.assertRaisesRegex(ValueError, "cue selection changed"):
            verify_delivery(str(moved))
        manifest.write_bytes(original)
        for name in [
            "ChangeHistory.jsonl",
            "Revision/ParentHistory.jsonl",
            clipped["files"]["B"],
        ]:
            log = moved / name
            raw = log.read_bytes()
            log.write_bytes(raw + b" ")
            with self.assertRaises(ValueError):
                verify_delivery(str(moved), receipt["manifest_sha256"])
            log.write_bytes(raw)
        (moved / receipt["stem_session"]).write_text("{}")
        with self.assertRaisesRegex(ValueError, "checksum"):
            verify_delivery(str(moved), receipt["manifest_sha256"])
        levels = result["revision_check"]["comparison"]["previews"]
        self.assertLessEqual(abs(levels["A"]["lufs"] - levels["B"]["lufs"]), 0.2)
        self.assertFalse(result["release_approved"])
        trial = listening.stem_revision_comparison(first)
        self.assertNotIn("mapping", trial)
        self.assertTrue(Path(trial["player"]).is_file())
        self.assertEqual(digest(Path(jobs.review_result(self.parent)["retained"])), sha)
        Path(self.original["report"]).parent.rename(self.root / "Archived")
        second = jobs.enqueue_stem_revision(first, [{"track": 2, "gain_db": -22}])[
            "job"
        ]
        again = self.complete(second)
        self.assertEqual(again["delivery"]["change_history"]["entries"], 3)
        from change_history import production_history

        history = production_history(job=second, limit=2)
        self.assertTrue(history["worker_hash_checked"])
        self.assertEqual([r["run"] for r in history["runs"]], [2, 3])
        self.assertEqual(history["next_offset"], 2)
        self.assertEqual(history["consecutive_holds"], 2)
        self.assertEqual(history["held_revisions"], 2)
        self.assertEqual(history["kept_revisions"], 0)
        self.assertEqual(history["retained_sha256"], sha)
        self.assertIn("new silent channel", history["runs"][0]["reasons"])
        self.assertEqual(
            history["runs"][0]["comparisons"][0]["first_events"][0]["channel"], 2
        )
        self.assertTrue(all(r["held"] for r in history["runs"]))
        self.assertNotIn(str(self.root), json.dumps(history))
        earlier = production_history(job=second, offset=history["next_offset"])
        self.assertEqual([r["run"] for r in earlier["runs"]], [1])
        self.assertIsNone(earlier["next_offset"])
        log = (Path(again["report"]).parent / "ChangeHistory.jsonl").read_text()
        self.assertNotIn(str(self.root), log)
        rows = [json.loads(line) for line in log.splitlines()]
        self.assertEqual([row["retained_sha256"] for row in rows], [sha] * 3)
        self.assertTrue(all(row["held"] for row in rows[1:]))
        self.assertEqual(rows[-1]["edits"][0]["gain_db"], -22)
        html = Path(again["report"]).read_text()
        self.assertIn("Track 2 · -22 dB", html)
        self.assertIn("Track 2 · mute", html)
        from change_history import _validate_chain

        with self.assertRaisesRegex(ValueError, "history link"):
            _validate_chain(log.replace("stem mix", "changed", 1).encode(), sha)
        self.assertEqual(again["stem_revision"]["prior_holds"], 1)
        self.assertEqual(again["stem_revision"]["base_job"], self.parent)
        saved = Path(again["report"]).parent / again["delivery"]["stem_session"]
        self.assertFalse(json.loads(saved.read_text())["tracks"][1]["controls"]["mute"])
        self.assertTrue(again["revision_check"]["keep_parent"])
        self.assertEqual(digest(Path(again["retained"])), sha)
        with self.assertRaisesRegex(ValueError, "Two consecutive"):
            jobs.enqueue_stem_revision(second, [{"track": 2, "gain_db": -1}])
        folder = Path(again["report"]).parent
        self.assertEqual(
            verify_delivery(str(folder))["retained"], "Revision/Parent.wav"
        )
        self.assertEqual(
            digest(folder / again["delivery"]["premaster"]),
            digest(Path(result["report"]).parent / receipt["premaster"]),
        )
        (folder / "Revision/Parent.wav").write_bytes(b"changed")
        with self.assertRaises(ValueError):
            jobs.review_result(second)

    def test_parallel_submissions(self):
        from concurrent.futures import ThreadPoolExecutor

        edits = [{"track": 1, "gain_db": -1.5}]
        before = set(self.root.glob("LGMS-Mix-*"))

        def submit():
            return jobs.enqueue_stem_revision(self.parent, edits)

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: submit(), range(2)))
        self.assertEqual(sum(item["existing"] for item in results), 1)
        child = results[0]["job"]
        self.assertEqual(results[1]["job"], child)
        self.assertEqual(len(set(self.root.glob("LGMS-Mix-*")) - before), 1)
        jobs.control_review(child, "pause")
        self.assertEqual(submit()["state"], "paused")
        jobs.control_review(child, "cancel")
        self.assertEqual(submit()["state"], "cancelled")
        retry = jobs.enqueue_stem_revision(self.parent, edits, retry_terminal=True)
        self.assertNotEqual(retry["job"], child)
        self.assertEqual(submit()["job"], retry["job"])
        Path(retry["session"]).write_text("{}")
        with self.assertRaisesRegex(ValueError, "session changed"):
            submit()

    def test_small_change(self):
        job = jobs.enqueue_stem_revision(self.parent, [{"track": 1, "gain_db": -0.5}])[
            "job"
        ]
        with jobs.database() as db:
            db.execute("UPDATE jobs SET attempts=1 WHERE id=?", (job,))
            jobs.mark(db, job, "running", "preflight")
        crash = subprocess.run(
            [sys.executable, "-c", CRASH, job, ""],
            cwd=Path(jobs.__file__).parent,
            start_new_session=True,
            timeout=150,
            check=False,
        )
        self.assertEqual(crash.returncode, 79)
        saved = Path(jobs.review_status(job)["folder"]) / "Revision/Parent.wav"
        self.assertEqual(digest(saved), digest(Path(self.original["retained"])))
        result = self.complete(job)
        self.assertTrue(result["recovered_from_master"])
        entries = (
            (Path(result["report"]).parent / "ChangeHistory.jsonl")
            .read_text()
            .splitlines()
        )
        self.assertEqual(len(entries), 2)
        self.assertTrue(json.loads(entries[-1])["recovered"])
        receipt = result["delivery"]
        self.assertEqual(receipt["premaster"], "Review/Premaster.wav")
        self.assertEqual(receipt["previous_premaster"], "Revision/ParentPremaster.wav")
        self.assertEqual(receipt["stem_session"], "Editable/MixSession.json")
        self.assertEqual(
            receipt["previous_stem_session_sha256"],
            self.original["delivery"]["stem_session_sha256"],
        )
        self.assertEqual(
            verify_delivery(str(Path(result["report"]).parent))[
                "previous_stem_session"
            ],
            "Revision/Editable/MixSession.json",
        )
        self.assertEqual(
            sum(h["stage"] == "master" for h in jobs.review_status(job)["history"]), 1
        )
        self.assertFalse(
            result["revision_check"]["keep_parent"], result["revision_check"]["reasons"]
        )
        self.assertEqual(result["technical_status"], "pass")
        self.assertEqual(result["retained"], result["revision_check"]["local_mix"])
        repeated = jobs.enqueue_stem_revision(
            self.parent, [{"gain_db": -0.5, "track": 1}]
        )
        self.assertEqual(repeated["job"], job)
        self.assertEqual(repeated["state"], "complete")
        data = json.loads(Path(result["delivery"]["manifest"]).read_text())
        data["revision_check"]["keep_parent"] = True
        Path(result["delivery"]["manifest"]).write_text(json.dumps(data))
        with self.assertRaisesRegex(ValueError, "decision changed"):
            jobs.review_result(job)
