import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
from scipy.io import wavfile

import listening


@unittest.skipUnless(
    shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg needed"
)
class Listening(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        env = patch.dict(
            os.environ, HOME=str(self.root), LGMS_AUDIO_ROOT=str(self.root)
        )
        env.start()
        self.addCleanup(env.stop)
        for i, f in enumerate((440, 480)):
            data = (
                4000 * (i + 1) * np.sin(2 * np.pi * f * np.arange(44100 * 6) / 44100)
            ).astype("int16")
            wavfile.write(self.root / f"secret{i}.wav", 44100, data)

    def pair(self):
        with patch("listening.secrets.randbelow", return_value=1):
            return listening.blind_compare("secret0.wav", "secret1.wav")

    def test_replay_identity_is_independent_of_label_and_container_depth(self):
        def replay(trial):
            with listening.database() as db:
                raw = db.execute(
                    "SELECT evidence FROM listening WHERE id=?", (trial,)
                ).fetchone()[0]
            return listening.replay_pair(json.loads(raw))

        original = replay(self.pair()["trial"])
        rate, samples = wavfile.read(self.root / "secret0.wav")
        wavfile.write(self.root / "wider.wav", rate, samples.astype(np.int32) << 16)
        with patch("listening.secrets.randbelow", return_value=0):
            second = listening.blind_compare("wider.wav", "secret1.wav")
        self.assertEqual(original, replay(second["trial"]))
        self.assertNotEqual(original[0], original[1])
        self.assertFalse(list(self.root.glob("LGMS-Replay-*")))

    def test_personal_replay_excludes_duplicates_and_changed_evidence(self):
        # Disposable local signals and simulated responses never enter a real cohort.
        paths = []
        for i in range(2):
            rate, x = wavfile.read(self.root / f"secret{i}.wav")
            wavfile.write(self.root / f"wide{i}.wav", rate, x.astype(np.int32) << 16)
        for i, prefix in enumerate(("secret", "wide")):
            sources = [self.root / f"{prefix}{j}.wav" for j in range(2)]
            context = {
                "expected": [listening.digest(p) for p in sources],
                "style": "fixture",
                "inputs": [prefix + "-bed", prefix + "-voice"],
                "processor": "selective",
            }
            with patch("listening.secrets.randbelow", return_value=i):
                pair = listening._compare(*sources, context)
            listening.blind_choice(pair["trial"], "A", "synthetic")
            paths.append(pair)
        first, latest = paths
        result = listening.vocal_preferences("Fixture")
        self.assertEqual(result["counts"]["adaptive"], 1)
        self.assertEqual(result["repeated"], 1)
        self.assertEqual(result["legacy_unpinned"], 0)
        self.assertEqual(result["trial_ids"], [latest["trial"]])
        with listening.database() as db:
            db.execute("UPDATE listening SET choice='B' WHERE id=?", (latest["trial"],))
        result = listening.vocal_preferences("fixture")
        self.assertEqual(result["unverified"], 1)
        self.assertEqual(result["trial_ids"], [first["trial"]])
        self.assertEqual(result["counts"]["dry"], 1)
        Path(first["player"]).with_name("A.wav").write_bytes(b"changed")
        prefs = listening.freeze_policy({"style": "fixture"}, "learn")["vocal_policy"]
        self.assertEqual(prefs["unverified"], 2)
        self.assertEqual(prefs["trial_ids"], [])
        self.assertEqual(prefs["mode"], "adaptive")
        self.assertFalse(list(self.root.glob("LGMS-Replay-*")))

    def test_legacy_and_concurrent_vote(self):
        sources = [self.root / f"secret{j}.wav" for j in range(2)]
        context = {
            "expected": [listening.digest(p) for p in sources],
            "style": "fixture",
            "inputs": ["bed", "voice"],
            "processor": "selective",
        }
        trial = listening._compare(*sources, context)["trial"]
        listening.blind_choice(trial, "neither", "synthetic")
        with listening.database() as db:
            db.execute("DELETE FROM preference_receipts WHERE trial=?", (trial,))
        legacy = listening.vocal_preferences("fixture")
        self.assertEqual(legacy["legacy_unpinned"], 1)
        self.assertEqual(legacy["counts"]["neither"], 1)
        replay = listening.replay_pair

        def concurrent(evidence):
            decoded = replay(evidence)
            with listening.database() as db:
                db.execute("UPDATE listening SET choice='tie' WHERE id=?", (trial,))
            return decoded

        with patch("listening.replay_pair", side_effect=concurrent):
            summary = listening.vocal_preferences("fixture")
        self.assertEqual(summary["unverified"], 1)
        self.assertEqual(summary["trial_ids"], [])

    def test_blind(self):
        pair = self.pair()
        pending = listening.listening_history()[0]
        self.assertNotIn("mapping", pending)
        self.assertNotIn(
            "secret", str(pair) + str(pending) + Path(pair["player"]).read_text()
        )
        result = listening.blind_choice(pair["trial"], "A", "prefer balance")
        self.assertEqual(result["preferred"], "second")
        levels = result["matched_levels"]
        self.assertLessEqual(abs(levels["A"]["lufs"] - levels["B"]["lufs"]), 0.2)
        self.assertEqual(listening.listening_history()[0], result)
        with self.assertRaises(ValueError):
            listening.blind_choice(pair["trial"], "B")

    def test_replay_rejects_swapped_order_and_altered_player(self):
        pair = self.pair()
        trial = pair["trial"]
        with listening.database() as db:
            raw = db.execute(
                "SELECT evidence FROM listening WHERE id=?", (trial,)
            ).fetchone()[0]
            altered = json.loads(raw)
            altered["order"].reverse()
            db.execute(
                "UPDATE listening SET evidence=? WHERE id=?",
                (json.dumps(altered), trial),
            )
        with self.assertRaisesRegex(ValueError, "reproduced"):
            listening.blind_choice(trial, "A")
        self.assertFalse(list(self.root.glob("LGMS-Replay-*")))
        with listening.database() as db:
            db.execute("UPDATE listening SET evidence=? WHERE id=?", (raw, trial))
        Path(pair["player"]).write_text("changed")
        with self.assertRaisesRegex(ValueError, "player changed"):
            listening.blind_choice(trial, "B")
        self.assertIsNone(listening.listening_history()[0]["choice"])

    def test_record_requires_unchanged_evidence(self):
        pair = self.pair()
        trial = pair["trial"]

        def change(evidence):
            with listening.database() as db:
                db.execute(
                    "UPDATE listening SET evidence=evidence || ' ' WHERE id=?", (trial,)
                )

        with (
            patch("listening.replay_pair", side_effect=change),
            self.assertRaisesRegex(ValueError, "trial changed"),
        ):
            listening.blind_choice(trial, "tie")
        self.assertIsNone(listening.listening_history()[0]["choice"])

    def test_acceptance_replays_completed_vote(self):
        import acceptance
        from projects import snapshot

        project = self.root / "Fixture.band"
        project.mkdir()
        (project / "Data").write_text("initial")
        work = Path(snapshot(str(project))["working"])
        (work / "Data").write_text("test edit")
        log = work.parent / "actions.jsonl"
        log.write_text(
            "".join(
                json.dumps([0, "visualfart", "gb_" + tool, state]) + "\n"
                for tool in (
                    "open_project",
                    "save_project",
                    "close_project",
                    "open_project",
                    "export_song",
                )
                for state in ("started", "returned")
            )
        )
        job = {
            "id": "example",
            "state": "complete",
            "source": str(work.parent / "Edited.wav"),
            "sha": "pass:fixture",
            "attempts": 1,
        }
        folder = listening.folder(job)
        (folder / "Review").mkdir(parents=True)
        a = (self.root / "secret0.wav").rename(work.parent / "Baseline.wav")
        b = (self.root / "secret1.wav").rename(folder / "Review/Candidate.wav")
        report = {
            "selected": str(b),
            "retained": str(b),
            "selected_sha256": listening.digest(b),
        }
        path = folder / "Production.json"
        path.write_text(json.dumps(report))
        with patch("listening.secrets.randbelow", return_value=0):
            trial = listening.blind_compare(str(a), str(b))["trial"]
        listening.blind_choice(trial, "B", "synthetic fixture")
        with (
            patch("acceptance.get", return_value=job),
            patch("acceptance.verify_output", return_value="pass"),
        ):
            result = acceptance.acceptance_preflight(str(work), job["id"])
            self.assertEqual(result["comparison_tool"], "blind_compare")
            self.assertEqual(result["baseline_binding"], "owner_confirmation_required")
            self.assertLessEqual(result["measured_gap_lu"], 0.2)
            self.assertFalse(result["live_operation_attested"])
            self.assertEqual(len(listening.listening_history()), 1)
            self.assertFalse(list(self.root.glob("LGMS-Preflight-*")))
            with self.assertRaisesRegex(ValueError, "outside the production"):
                acceptance.acceptance_preflight(str(work), job["id"], str(b))
            self.assertEqual(acceptance.proof(str(work), job["id"], trial)[5], "second")
            path.write_text(json.dumps(dict(report, retained=str(a))))
            with self.assertRaisesRegex(ValueError, "production files"):
                acceptance.proof(str(work), job["id"], trial)
            path.write_text(json.dumps(report))
            with listening.database() as db:
                raw = db.execute(
                    "SELECT evidence FROM listening WHERE id=?", (trial,)
                ).fetchone()[0]
                altered = json.loads(raw)
                altered["levels"]["A"]["gain_db"] += 1
                db.execute(
                    "UPDATE listening SET evidence=? WHERE id=?",
                    (json.dumps(altered), trial),
                )
            with self.assertRaisesRegex(ValueError, "reproduced"):
                acceptance.proof(str(work), job["id"], trial)
        self.assertEqual(acceptance.acceptance_status()["registered"], 0)

    def test_changed(self):
        pair = self.pair()
        Path(pair["player"]).with_name("B.wav").write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "Preview changed"):
            listening.blind_choice(pair["trial"], "tie")
        self.assertIsNone(listening.listening_history()[0]["choice"])

    def test_non_edit_choices(self):
        with listening.database() as db:
            for vote in ("tie", "neither", "A"):
                db.execute(
                    "INSERT INTO listening(id,evidence,created,choice) VALUES(?,?,?,?)",
                    (vote, "{}", 1, vote),
                )
        for vote in ("tie", "neither", "A", "unknown"):
            with self.assertRaises(ValueError):
                listening.enqueue_vocal_choice(vote)
        with listening.database() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM jobs").fetchone()[0], 0)

    def test_revision_vote_with_fallback(self):
        def result(job):
            parent = job == "parent"
            path = self.root / ("secret0.wav" if parent else "secret1.wav")
            key = "source_sha256" if parent else "candidate_sha256"
            return {
                "retained": str(path),
                "whole_mix": {
                    "technical_status": "review" if parent else "pass",
                    key: listening.digest(path),
                },
                "vocal_revision": {"parent_job": "parent"} if not parent else None,
            }

        with (
            patch("jobs.review_result", side_effect=result),
            patch("listening.secrets.randbelow", return_value=1),
        ):
            trial = listening.vocal_revision_comparison("child")
        self.assertNotIn("preferred_job", listening.listening_history()[0])
        vote = listening.blind_choice(trial["trial"], "A", "synthetic fixture")
        self.assertEqual(vote["preferred_job"], "child")
        self.assertFalse(vote["release_approved"])
        with self.assertRaisesRegex(ValueError, "vocal edit comparison"):
            listening.enqueue_vocal_choice(trial["trial"])

    def test_revision_identity(self):
        evidence = {
            "folder": str(self.root),
            "order": [0, 1],
            "revision_jobs": {"first": "parent", "second": "child"},
            "before": [{}, {}],
            "levels": {},
        }
        for order in ([0, 1], [1, 0]):
            evidence["order"] = order
            for choice in (None, "tie", "neither", "A", "B"):
                row = {
                    "id": "trial",
                    "choice": choice,
                    "reason": "",
                    "evidence": json.dumps(evidence),
                }
                result = listening._summary(row)
                if not choice:
                    self.assertNotIn("preferred_job", result)
                elif choice in ("tie", "neither"):
                    self.assertIsNone(result["preferred_job"])
                else:
                    self.assertEqual(
                        result["preferred_job"],
                        ("parent", "child")[order["AB".index(choice)]],
                    )

    def test_original_only(self):
        with self.assertRaises(ValueError):
            listening.blind_compare("secret0.wav", "secret0.wav")


class PreferencePattern(unittest.TestCase):
    def vote(self, i, choice="A", style="folk", reverse=False, voice=None):
        return {
            "id": str(i),
            "choice": choice,
            "evidence": json.dumps(
                {
                    "sha": ["a", "b"],
                    "order": [1, 0] if reverse else [0, 1],
                    "vocal_trial": {
                        "style": style,
                        "expected": ["a", "b"],
                        "inputs": ["b" + str(i), voice or "v" + str(i)],
                    },
                }
            ),
        }

    def test_style_and_duplicates(self):
        rows = [
            self.vote(1),
            self.vote(2, "B", reverse=True),
            self.vote(3, voice="v2"),
            self.vote(4, style="rock"),
            self.vote(1, "B"),
            {"evidence": "{}"},
        ]
        result = listening._pattern(rows, "folk")
        self.assertEqual(result["trial_ids"], ["1", "2"])
        self.assertIsNone(result["recommendation"])
        rows.extend([self.vote(5), self.vote(6, "tie")])
        self.assertEqual(listening._pattern(rows, "folk")["recommendation"], "dry")
        rows.append(self.vote(7, "neither"))
        self.assertIsNone(listening._pattern(rows, "folk")["recommendation"])

    def test_recency_limit(self):
        rows = [self.vote(i, "B") for i in range(12)] + [
            self.vote(i) for i in range(12, 32)
        ]
        result = listening._pattern(rows, "folk")
        self.assertEqual(result["recommendation"], "adaptive")
        self.assertEqual(len(result["trial_ids"]), 12)
