"""Reproducible paired excerpts from local synthetic 24-bit previews."""

import tempfile
import unittest
import wave
from pathlib import Path

import numpy as np
from scipy.io import wavfile

from bounce import digest
from cue_pairs import build

RATE = 16000


class Pairs(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.samples = np.random.default_rng(73).integers(
            -8388607, 8388607, size=RATE * 18, dtype=np.int32
        )
        self.samples[:4] = [-8388608, -1, 0, 8388607]

    def pair(self, prefix):
        levels = {}
        for label in "AB":
            path = self.root / (prefix + label + ".wav")
            path.parent.mkdir(exist_ok=True)
            stereo = np.column_stack(
                (
                    self.samples,
                    self.samples
                    if label == "A"
                    else np.clip(-self.samples, -8388608, 8388607),
                )
            )
            with wave.open(str(path), "wb") as out:
                out.setparams((2, 3, RATE, len(stereo), "NONE", "PCM"))
                out.writeframes(
                    stereo.astype("<i4").view(np.uint8).reshape(-1, 4)[:, :3].tobytes()
                )
            levels[label] = {"sha256": digest(path), "lufs": -18.0}
        return levels

    def test_windows(self):
        events = [
            {
                "issue": "brief mono cancellation",
                "second": second,
                "start_frame": round(second * RATE),
            }
            for second in (0.05, 0.2, 7.75, 17.99)
        ]
        review = {"trials": [{"events": events}], "previews": self.pair("Review/")}
        clips, files = build(self.root, {}, review, write=True)
        self.assertEqual(
            [x["start_frame"] for x in clips], [0, round(5.75 * RATE), 13 * RATE]
        )
        self.assertEqual(len(files), 12)
        for item in clips:
            first = item["start_frame"]
            self.assertEqual(item["cue_frame"] + first, item["event"]["start_frame"])
            expected = self.samples[first : first + 5 * RATE]

            def audio(key, item=item):
                path = self.root / item["files"][key]
                self.assertEqual(digest(path), files[item["files"][key]])
                return wavfile.read(path)[1] >> 8

            np.testing.assert_array_equal(audio("A")[:, 0], expected)
            np.testing.assert_array_equal(audio("MonoA"), expected)
            self.assertFalse(audio("MonoB").any())
        self.assertEqual(build(self.root, {}, review), (clips, files))

    def test_held_chain_and_earlier_master(self):
        events = [{"issue": "level shift", "second": 1}]
        report = {
            "revision_check": {
                "keep_parent": True,
                "comparison": {"previews": self.pair("Revision/"), "events": events},
                "chain_comparison": {"events": events},
            },
            "whole_mix": {
                "events": events,
                "previews": self.pair("OriginalComparison/"),
            },
        }
        review = {
            "trials": [{"events": events}, {"events": []}],
            "earlier_previews": self.pair("Review/Earlier"),
        }
        clips, files = build(self.root, report, review, write=True)
        self.assertEqual(
            [c["previews"] for c in clips],
            ["Revision/", "OriginalComparison/", "Review/Earlier"],
        )
        self.assertEqual(len(files), 6)
        self.assertEqual(clips[-1]["labels"]["B"], "Mastering trial 1")
        self.assertEqual(clips[0]["labels"]["B"], "Proposed revision")
        report["revision_check"]["keep_parent"] = False
        report["revision_check"]["chain_comparison"]["previews"] = self.pair(
            "Revision/Chain"
        )
        self.assertEqual(
            build(self.root, report, review)[0][1]["previews"], "Revision/Chain"
        )

    def test_guards(self):
        levels = self.pair("Review/")
        review = {
            "previews": levels,
            "trials": [{"events": [{"issue": "no timestamp"}]}],
        }
        self.assertEqual(build(self.root, {}, review, write=True), ([], {}))
        self.assertFalse((self.root / "Listen").exists())
        review["trials"][0]["events"][0]["second"] = 2
        levels["A"]["lufs"] = -15
        with self.assertRaisesRegex(ValueError, "Unmatched"):
            build(self.root, {}, review)
        levels["A"]["lufs"] = -18
        (self.root / "Review/A.wav").write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "source changed"):
            build(self.root, {}, review)
