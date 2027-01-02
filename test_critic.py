import os
import shutil
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

import numpy as np

from critic import compare_sections, evaluate, inspect_transients
from engineering import loudness
from selection import _render_level, select_master


class Critic(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        env = patch.dict(os.environ, LGMS_AUDIO_ROOT=tmp.name)
        env.start()
        self.addCleanup(env.stop)
        self.a = self.root / "a.wav"
        self.b = self.root / "b.wav"
        self.tone = np.round(
            500000 * np.sin(np.arange(44100 * 4) * 2 * np.pi * 440 / 44100)
        ).astype("<i4")
        self.write(self.a, self.tone, self.tone)

    def write(self, path, left, right):
        with wave.open(str(path), "wb") as f:
            f.setparams((2, 3, 44100, 0, "NONE", "PCM"))
            pcm = np.column_stack((left, right)).astype("<i4")
            f.writeframes(pcm.view(np.uint8).reshape(-1, 4)[:, :3].tobytes())

    def test_events(self):
        right = self.tone.copy()
        right[44100:88200] *= -1
        right[88200:132300] = 0
        self.write(self.b, self.tone, right)
        events = compare_sections(self.a, self.b, 0)
        self.assertEqual(
            {(e["issue"], e["second"]) for e in events},
            {
                ("mono cancellation", 1),
                ("negative waveform correlation", 1),
                ("level shift", 2),
            },
        )
        source = {"dbtp": -6, "lufs": -21, "lra": 6}
        candidate = {"dbtp": -2, "lufs": -16, "lra": 6, "silent_channel": False}
        decision = evaluate(
            self.a,
            self.b,
            {
                "source": source,
                "candidate": candidate,
                "target_lufs": -16,
                "ceiling_dbtp": -1,
                "failures": [],
                "review": [],
            },
        )
        self.assertFalse(decision["promote"])

    def test_short_dropout_and_inversion(self):
        y = self.tone.copy()
        y[44100 : 44100 + 1500] = 0
        y[-2500:] *= -1
        self.write(self.b, self.tone, y)
        self.assertEqual(compare_sections(self.a, self.b, 0), [])
        events = inspect_transients(self.a, self.b, 0)
        self.assertEqual(
            {r["issue"] for r in events}, {"dropout", "short polarity reversal"}
        )
        self.assertEqual({r["channel"] for r in events}, {2})
        self.assertAlmostEqual(events[0]["second"], 1, delta=0.03)

    def stereo_pair(self):
        side = np.round(160000 * np.sin(np.arange(len(self.tone)) * 2 * np.pi * 910 / 44100))
        return self.tone + side, self.tone - side

    def test_short_stereo_reversal(self):
        from delivery import _finding

        left, right = self.stereo_pair()
        self.write(self.a, left, right)
        start, stop = 38 * 1102, 42 * 1102
        left[start:stop], right[start:stop] = right[start:stop].copy(), left[start:stop].copy()
        self.write(self.b, left * 2, right * 2)
        self.assertEqual(compare_sections(self.a, self.b, 6.02, short_checks=True), [])
        events = inspect_transients(self.a, self.b, 6.02, stereo_checks=True)
        self.assertEqual([e["issue"] for e in events], ["stereo side reversal"] * 2)
        self.assertEqual(events[0]["start_frame"], start)
        self.assertEqual(events[1]["end_frame"], stop)
        self.assertEqual(events[0]["end_frame"], events[1]["start_frame"])
        self.assertEqual(events[0]["side_correlation"], -1)
        self.assertIn("side correlation -1.00", _finding(events[0]))

    def test_stereo_width_and_balance(self):
        left, right = self.stereo_pair()
        self.write(self.a, left, right)
        self.write(self.b, self.tone, self.tone)
        for src, dst, issue in [(self.a, self.b, "stereo narrowing"),
                                (self.b, self.a, "stereo widening")]:
            events = inspect_transients(src, dst, 0, stereo_checks=True)
            self.assertEqual({e["issue"] for e in events}, {issue})
        self.write(self.b, left, right / 2)
        events = inspect_transients(self.a, self.b, 0, stereo_checks=True)
        self.assertIn("stereo balance shift", {e["issue"] for e in events})

    def test_linked_stereo_gain_and_faint_side(self):
        left, right = self.stereo_pair()
        self.write(self.a, left, right)
        gain = 1.5 + 0.1 * np.sin(np.arange(len(left)) / 400)
        self.write(self.b, left * gain, right * gain)
        self.assertEqual(inspect_transients(self.a, self.b, 3.52, stereo_checks=True), [])
        self.write(self.a, self.tone + 3, self.tone - 3)
        self.write(self.b, self.tone - 3, self.tone + 3)
        self.assertEqual(inspect_transients(self.a, self.b, 0, stereo_checks=True), [])

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "Media tools required")
    def test_swapped_level_master_retains_premaster(self):
        left, right = self.stereo_pair()
        self.write(self.a, left, right)
        self.write(self.b, 2 * right, 2 * left)
        target = loudness(str(self.b))["lufs"]
        self.b.unlink()

        def swap(source, filters, *args):
            self.write(Path(args[-1]), 2 * right, 2 * left)

        with patch("selection.ffmpeg", side_effect=swap):
            report = select_master(self.a, self.b, target, lambda stage: None)
        self.assertEqual(report["failures"], [])
        self.assertEqual(report["selected_file"], "Premaster.wav")
        self.assertEqual(report["technical_status"], "review")
        self.assertEqual(report["stop_reason"], "signal changes require listening")
        self.assertIn("stereo side reversal", {e["issue"] for e in report["trials"][0]["events"]})

    def test_tail_and_silence(self):
        self.write(self.b, self.tone[:-1], self.tone[:-1])
        self.assertEqual(inspect_transients(self.a, self.b, 0)[0]["delta_frames"], -1)
        silent = self.tone.copy()
        silent[4000:8000] = 0
        self.write(self.a, silent, silent)
        self.write(self.b, self.tone, self.tone)
        self.assertIn(
            "new signal in quiet passage",
            {e["issue"] for e in inspect_transients(self.a, self.b, 0)},
        )

    def test_cross_boundary_fold_and_dropout(self):
        right = self.tone.copy()
        right[99 * 441 : 101 * 441] *= -1
        right[198 * 441 : 204 * 441] = 0
        self.write(self.b, self.tone, right)
        self.assertEqual(compare_sections(self.a, self.b, 0), [])
        events = compare_sections(self.a, self.b, 0, short_checks=True)
        self.assertEqual(len(events), 2)
        fold, drop = events
        self.assertEqual(fold["issue"], "brief mono cancellation")
        self.assertEqual((fold["second"], fold["end_second"]), (0.99, 1.01))
        self.assertEqual(drop["issue"], "brief channel dropout")
        self.assertEqual(drop["channel"], 2)
        self.assertEqual(
            (drop["start_frame"], drop["end_frame"]), (198 * 441, 204 * 441)
        )
        self.assertEqual(drop["affected_windows"], 5)

    def test_no_new_cancellation(self):
        self.write(self.a, self.tone, -self.tone)
        self.write(self.b, self.tone * 2, -self.tone * 2)
        self.assertEqual(compare_sections(self.a, self.b, 6.02, short_checks=True), [])
        self.write(self.a, self.tone, self.tone)
        self.write(self.b, self.tone // 32, self.tone // 32)
        self.assertEqual(
            compare_sections(self.a, self.b, -30.103, short_checks=True), []
        )
        self.write(self.a, self.tone // 128, self.tone // 128)
        self.write(self.b, self.tone // 128, -self.tone // 128)
        events = compare_sections(self.a, self.b, 0, short_checks=True)
        self.assertFalse(any("brief" in event["issue"] for event in events))

    def test_short_tail(self):
        signal = self.tone[: 44100 + 882]
        right = signal.copy()
        right[-882:] = 0
        self.write(self.a, signal, signal)
        self.write(self.b, signal, right)
        events = compare_sections(self.a, self.b, 0, short_checks=True)
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["second"], 1)
        self.assertEqual(events[0]["end_frame"], len(signal))

    def test_transparent(self):
        self.write(self.b, self.tone * 2, self.tone * 2)
        self.assertEqual(compare_sections(self.a, self.b, 6.02), [])
        self.assertEqual(inspect_transients(self.a, self.b, 6.02), [])

    @unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg required")
    def test_already_compliant(self):
        target = loudness(str(self.a))["lufs"]
        report = select_master(self.a, self.b, target, lambda stage: None)
        self.assertEqual(report["selected_file"], "Premaster.wav")
        self.assertEqual(report["passes"], 0)
        self.assertEqual(self.a.read_bytes(), self.b.read_bytes())

    @unittest.skipUnless(
        shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg required"
    )
    def test_regression(self):
        def damaged(source, destination, target):
            right = self.tone.copy()
            right[44100:88200] *= -1
            self.write(destination, self.tone, right)
            return {"passes": 1}

        with (
            patch("selection._render_level", side_effect=damaged),
            patch("selection.loudness", return_value={"dbtp": 0, "lufs": -28}),
        ):
            report = select_master(self.a, self.b, -16, lambda stage: None)
        self.assertEqual(report["selected_file"], "Premaster.wav")
        self.assertEqual(report["selected_sha256"], report["source_sha256"])
        self.assertGreater(report["trials"][0]["event_count"], 0)

    @unittest.skipUnless(
        shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg required"
    )
    def test_two_rejected_strategies(self):
        # Reject both measured strategies and retain the earlier audio.
        with (
            patch(
                "selection.evaluate",
                return_value={"promote": False, "reasons": ["miss"], "event_count": 0},
            ),
            patch("selection._render_level", wraps=_render_level) as second,
        ):
            report = select_master(self.a, self.b, -16, lambda stage: None)
        self.assertEqual(len(report["trials"]), 2)
        self.assertEqual(report["selected_file"], "Premaster.wav")
        self.assertEqual(report["technical_status"], "review")
        second.assert_called_once()
