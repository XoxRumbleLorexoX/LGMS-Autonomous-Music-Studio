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
from delivery_inventory import verify_delivery
from pitch_preview import integer_audio
from structure import analyse, transition_map, verify_map
from transition_preview import _apply, verify_transition

RATE = 16000


def pattern(rate=RATE, gain=0.6):
    rng = np.random.default_rng(444)
    phrase = rng.normal(size=(rate * 5, 2)) * 0.026
    phrase[:, 1] *= 0.05
    phrase[rate : rate * 2] *= 1.8
    phrase[3 * rate : 4 * rate] *= 0.75
    between = rng.normal(size=(rate * 5, 2)) * 0.022
    return np.concatenate((phrase, between, gain * phrase)).astype(np.float32)


class Returns(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(
            patch.dict(os.environ, HOME=str(self.root), LGMS_AUDIO_ROOT=str(self.root))
        )

    def test_quiet_return(self):
        for rate in (16000, 16001, 44100):
            x = pattern(rate)
            record = analyse(x, rate, "mix")
            (cue,) = record["repeated_passages"]
            self.assertEqual(
                [cue[k] for k in ("first_s", "return_s", "duration_s")], [0, 10, 5]
            )
            self.assertAlmostEqual(cue["return_change_db"], -4.44, places=2)
            src = np.rint(x * 2**31).astype(np.int32)
            y = src.copy()
            (edit,) = _apply(y, rate, record)
            self.assertEqual(edit["kind"], "repeated_passage")
            self.assertGreater(edit["after_db"], edit["before_db"] + 0.3)
            self.assertLess(edit["after_db"], 0)
            self.assertLessEqual(edit["maximum_cut_db"], 1.5)
            np.testing.assert_array_equal(y[5 * rate - 1 :], src[5 * rate - 1 :])
            np.testing.assert_array_equal(y[0], src[0])
            self.assertTrue(np.all(abs(y) <= abs(src)))

    def test_different_quiet_channel(self):
        x = pattern()
        x[-RATE:, 1] *= -1
        # Break the first half too so no aligned four-second window survives.
        x[-4 * RATE : -3 * RATE, 1] *= -1
        self.assertFalse(analyse(x, RATE, "mix")["repeated_passages"])

    def test_no_unjustified_edit(self):
        for gain in (1.0, 1.5, -0.6):
            x = pattern(gain=gain)
            record = analyse(x, RATE, "mix")
            self.assertEqual(bool(record["repeated_passages"]), gain == 1.5)
            self.assertFalse(_apply((x * 2**31).astype(np.int32), RATE, record))
        x = pattern()
        x[-5 * RATE :] = x[-5 * RATE :][::-1]
        self.assertFalse(analyse(x, RATE, "mix")["repeated_passages"])

    def test_prior_map(self):
        path = self.root / "fixture.wav"
        wavfile.write(path, RATE, (pattern() * 32767).astype(np.int16))
        record = transition_map(path.name)
        record.pop("source_sha256")
        record.pop("repeated_passages")
        verify_map(path, "mix", record, repeats=False)
        with self.assertRaisesRegex(ValueError, "Transition map"):
            verify_map(path, "mix", record)

    @unittest.skipUnless(
        shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg needed"
    )
    def test_delivery(self):
        src = self.root / "mix.wav"
        wavfile.write(src, RATE, (pattern() * 32767).astype(np.int16))
        saved = src.read_bytes()
        job = jobs.enqueue_production(src.name)["job"]
        self.assertTrue(jobs.worker())
        result = jobs.review_result(job)
        item = result["transition_preview"]
        self.assertEqual(item["status"], "preview", item)
        self.assertLessEqual(
            abs(item["previews"]["A"]["lufs"] - item["previews"]["B"]["lufs"]), 0.2
        )
        self.assertFalse(item["applied_to_mix"])
        page = Path(result["report"])
        self.assertIn("Softened the first passage", page.read_text())
        root = page.parent
        np.testing.assert_array_equal(
            integer_audio(root / "Transition/Alternative.wav")[5 * RATE :],
            integer_audio(src)[5 * RATE :],
        )
        self.assertEqual(src.read_bytes(), saved)
        item = json.loads(json.dumps(item))
        item["edits"][0]["return_s"] = 6
        with self.assertRaisesRegex(ValueError, "replay"):
            verify_transition(
                root, jobs.digest(src), result["diagnosis"]["transition_map"], item
            )
        moved = root.rename(self.root / "Moved")
        src.rename(self.root / "Offline.wav")
        self.assertTrue(verify_delivery("Moved", job=job)["repeat_edit_replayed"])
        path = moved / "Production.json"
        report = json.loads(path.read_text())
        report["diagnosis"]["transition_map"]["repeated_passages"][0]["return_s"] = 8
        path.write_text(json.dumps(report))
        with self.assertRaisesRegex(ValueError, "Transition map"):
            verify_delivery("Moved")
