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
