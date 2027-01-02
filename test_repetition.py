import json
import os
import shutil
import tempfile
import unittest
import wave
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


def shifted(rate=RATE, offset=3473, tail=1):
    x = pattern(rate)
    first = 1193
    a = x[: 5 * rate + tail]
    bed = x[5 * rate : 10 * rate]
    samples = np.vstack((bed[:first], a, bed, bed[:offset], 0.6 * a, bed[-391:]))
    return (
        np.rint(samples * 32767).astype(np.int16),
        first,
        first + len(a) + len(bed) + offset,
        len(a),
    )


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

    def test_sample_offsets(self):
        for rate, offset, tail in (
            (16000, 1, 0),
            (16001, 3473, 1),
            (44100, 8021, 1117),
        ):
            samples, first, second, frames = shifted(rate, offset, tail)
            x = samples.astype(np.float32) / 32768
            record = analyse(x, rate, "mix")
            (cue,) = record["repeated_passages"]
            self.assertEqual(
                (cue["first_frame"], cue["return_frame"], cue["frames"]),
                (first, second, frames),
            )
            y = samples.astype(np.int32) << 16
            original = y.copy()
            (edit,) = _apply(y, rate, record)
            self.assertEqual(edit["return_frame"], second)
            np.testing.assert_array_equal(y[: first + 1], original[: first + 1])
            np.testing.assert_array_equal(
                y[first + frames - 1 :], original[first + frames - 1 :]
            )
            self.assertFalse(np.array_equal(y, original))

    def test_drift_and_inversion(self):
        samples, _, second, frames = shifted()
        for reverse in (False, True):
            x = samples.astype(np.float32) / 32768
            if reverse:
                x[second : second + frames] *= -1
            else:
                x = np.delete(x, second + 2 * RATE, axis=0)
            self.assertFalse(analyse(x, RATE, "mix")["repeated_passages"])

    def test_legacy_grid(self):
        samples, _, _, _ = shifted()
        wavfile.write(self.root / "old.wav", RATE, samples)
        record = analyse(
            samples.astype(np.float32) / 32768, RATE, "mix", sample_offsets=False
        )
        self.assertNotIn("repeat_alignment", record)
        self.assertFalse(record["repeated_passages"])
        verify_map(self.root / "old.wav", "mix", record, sample_offsets=False)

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
        record.pop("repeat_alignment")
        verify_map(path, "mix", record, repeats=False)
        with self.assertRaisesRegex(ValueError, "Transition map"):
            verify_map(path, "mix", record)

    @unittest.skipUnless(
        shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg needed"
    )
    def test_delivery(self):
        src = self.root / "mix.wav"
        samples, first, second, frames = shifted()
        wavfile.write(src, RATE, samples)
        saved = src.read_bytes()
        job = jobs.enqueue_production(src.name)["job"]
        self.assertTrue(jobs.worker())
        result = jobs.review_result(job)
        item = result["transition_preview"]
        self.assertEqual(item["status"], "preview", item)
        self.assertEqual(item["edits"][0]["return_frame"], second)
        self.assertLessEqual(
            abs(item["previews"]["A"]["lufs"] - item["previews"]["B"]["lufs"]), 0.2
        )
        self.assertFalse(item["applied_to_mix"])
        page = Path(result["report"])
        self.assertIn("Softened the first passage", page.read_text())
        root = page.parent
        clips = [
            c
            for c in result["delivery"]["listening_cues"]
            if c["previews"] == "Transition/"
        ]
        self.assertEqual([c["start_frame"] for c in clips], [first, second])
        for clip in clips:
            for label in "AB":
                with (
                    wave.open(str(root / clip["files"][label]), "rb") as excerpt,
                    wave.open(
                        str(root / "Transition" / (label + ".wav")), "rb"
                    ) as preview,
                ):
                    preview.setpos(clip["start_frame"])
                    self.assertEqual(
                        excerpt.readframes(5 * RATE), preview.readframes(5 * RATE)
                    )
        np.testing.assert_array_equal(
            integer_audio(root / "Transition/Alternative.wav")[first + frames :],
            integer_audio(src)[first + frames :],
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
