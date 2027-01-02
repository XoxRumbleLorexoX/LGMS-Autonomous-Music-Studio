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
import room
import room_learning as learn
from room_session import prepare_room_session


class Learning(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(
            patch.dict(os.environ, HOME=str(self.root), LGMS_AUDIO_ROOT=str(self.root))
        )
        jobs.save_preference("style", "Ambient")

    def test_decoded_depth(self):
        samples = np.arange(-16000, 16000, dtype=np.int16)
        wavfile.write(self.root / "one.wav", 16000, samples)
        wavfile.write(self.root / "two.wav", 16000, samples.astype(np.int32) * 65536)
        self.assertEqual(learn._identity("one.wav"), learn._identity("two.wav"))

    def test_policy(self):
        info = {
            "style": "ambient",
            "backing": None,
            "effect": {
                "impulse_sha256": None,
                "synthetic_decay_s": 1.2,
                "return_db": -16,
            },
            "predelay_ms": 18,
        }
        with jobs.database() as db:
            for i in range(16):
                db.execute(
                    "INSERT INTO listening(id,evidence,choice,created,decided) VALUES(?,?,?,?,?)",
                    (str(i), json.dumps({"room_trial": info}), "A", 1, i + 2),
                )

        def mock_vote(row, *args):
            i = int(row["id"])
            return {i if i != 14 else 15}, "room" if i >= 6 else "tie"

        with patch.object(learn, "_verified", side_effect=mock_vote):
            result = learn.room_preferences()
            self.assertEqual(result["repeated"], 1)
            self.assertEqual(result["counts"]["room"], 9)
            self.assertEqual(result["counts"]["tie"], 3)
            self.assertEqual(result["recommendation"], "room")
            self.assertEqual(len(result["trial_ids"]), 12)
            for query in (
                {"style": "other"},
                {"with_backing": True},
                {"predelay_ms": 10},
                {"return_db": -15},
                {"decay_s": 2},
            ):
                self.assertFalse(learn.room_preferences(**query)["trial_ids"])
        for dry, expected in ((8, None), (9, "dry")):
            with patch.object(
                learn,
                "_verified",
                side_effect=lambda row, *_, dry=dry: (
                    {row["id"]},
                    "dry" if int(row["id"]) >= 16 - dry else "neither",
                ),
            ):
                self.assertEqual(learn.room_preferences()["recommendation"], expected)
        self.assertEqual(learn.room_preferences()["unverified"], 16)

    @unittest.skipUnless(
        shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg required"
    )
    def test_local_replay(self):
        rng = np.random.default_rng(71)
        for i in range(3):
            name = f"take{i}.wav"
            wavfile.write(
                self.root / name,
                16000,
                rng.integers(-8000, 8000, 32000, dtype=np.int16),
            )
            with patch("listening.secrets.randbelow", return_value=i % 2):
                pair = room.room_comparison(name)
            listening.blind_choice(
                pair["trial"], "A" if i % 2 else "B", "synthetic test"
            )
        jobs.save_preference("style", "new style")
        self.assertFalse(learn.room_preferences()["trial_ids"])
        wavfile.write(
            self.root / "new.wav",
            16000,
            rng.integers(-4500, 4500, 32000, dtype=np.int16),
        )
        prepared = prepare_room_session("new.wav", style=" AMBIENT ")
        result = prepared["policy"]
        self.assertEqual(prepared["selected"], "room", prepared)
        self.assertEqual(result["counts"]["room"], 3)
        self.assertEqual(result["recommendation"], "room")
        self.assertFalse(result["release_approved"])
        with jobs.database() as db:
            db.execute("UPDATE listening SET choice='tie' WHERE id=?", (pair["trial"],))
        (self.root / "take0.wav").write_bytes(b"modified")
        result = learn.room_preferences("ambient")
        self.assertIsNone(result["recommendation"])
        self.assertEqual(result["unverified"], 2)
        self.assertEqual(result["counts"]["room"], 1)
