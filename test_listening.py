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
