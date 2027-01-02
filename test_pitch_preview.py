"""Synthetic pitch tests. No recorded voices, release approvals or listening votes."""

import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
from scipy.io import wavfile

import jobs
from pitch_preview import _try, pitch_preview, verify_pitch
from test_vocal_review import save, tone

MEDIA = shutil.which("ffmpeg") and shutil.which("ffprobe")


class Pitch(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(
            patch.dict(os.environ, HOME=str(self.root), LGMS_AUDIO_ROOT=str(self.root))
        )
        self.a = self.root / "Lead.wav"
        self.b = self.root / "Guide.wav"
        save(self.a, tone(225, 0.12))
        save(self.b, tone())

    def test_both_directions(self):
        for sr in (16000, 24000, 44100, 48000):
            for hz in (215, 225):
                with self.subTest(rate=sr, hz=hz):
                    region = slice(sr * 5 // 4, sr * 11 // 4)
                    x = tone(hz, rate=sr)[region]
                    source = np.column_stack((x, -x * 0.6))
                    new, result = _try(source, tone(rate=sr)[region], sr)
                    self.assertLess(abs(result["after_cents"]), 17)
                    self.assertGreater(abs(result["before_cents"]), 35)
                    self.assertEqual(new.shape, source.shape)
                    np.testing.assert_allclose(new[:, 1], -0.6 * new[:, 0], atol=1e-7)
                    np.testing.assert_allclose(new[[0, -1]], source[[0, -1]], atol=1e-7)
                    # Independent spectral peak on the middle second.
                    freq = np.argmax(abs(np.fft.rfft(new[sr // 4 : sr * 5 // 4, 0])))
                    self.assertLessEqual(abs(freq - 220), 2)

    def test_unstable_or_unsafe(self):
        region = slice(30000, 66000)
        x = tone(225)[region]
        y = tone()[region]
        self.assertIsNone(_try(x * 0, y, 24000))
        self.assertIsNone(_try(x * 6, y, 24000))
        self.assertIsNone(_try(x, y * 0, 24000))
        self.assertIsNone(_try(y, y, 24000))
        t = np.arange(len(x))[:, None] / 24000
        self.assertIsNone(
            _try(
                0.2 * np.sin(2 * np.pi * 225 * t + np.sin(2 * np.pi * 5 * t) * 1.25),
                y,
                24000,
            )
        )

    def test_skip(self):
        for hz in (220, 221, 250, 440):
            save(self.a, tone(hz))
            result = pitch_preview(str(self.a), str(self.b))
            self.assertEqual(result["status"], "unchanged")
            self.assertFalse((Path(result["folder"]) / "Pitch").exists())
            self.assertFalse(result["edits"])

    @unittest.skipUnless(MEDIA, "FFmpeg required")
    def test_bit_preservation(self):
        samples = (tone(225, 0.12) * 2**31).astype("int32")
        samples[:3000, 0] = np.arange(3000) * 13 + 17
        wavfile.write(self.a, 24000, samples)
        saved = [p.read_bytes() for p in (self.a, self.b)]
        result = pitch_preview(str(self.a), str(self.b))
        self.assertEqual(result["status"], "preview")
        self.assertFalse(result["applied_to_mix"])
        folder = Path(result["folder"])
        self.assertEqual((folder / "Inputs/source.wav").read_bytes(), saved[0])
        self.assertEqual((folder / "Inputs/guide.wav").read_bytes(), saved[1])
        self.assertEqual(saved, [p.read_bytes() for p in (self.a, self.b)])
        sr, out = wavfile.read(folder / "Pitch/Alternative.wav")
        self.assertEqual(sr, 24000)
        self.assertEqual(out.shape, samples[:, 0].shape)
        edit = result["edits"][0]
        start, end = edit["start_frame"], edit["end_frame"]
        np.testing.assert_array_equal(out[:start], samples[:start, 0])
        np.testing.assert_array_equal(out[end:], samples[end:, 0])
        self.assertFalse(np.array_equal(out[start:end], samples[start:end, 0]))
        self.assertLessEqual(
            abs(result["previews"]["A"]["lufs"] - result["previews"]["B"]["lufs"]), 0.2
        )
        (folder / "Pitch/B.wav").write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "changed"):
            verify_pitch(
                folder,
                {"vocal": jobs.digest(self.a), "guide": jobs.digest(self.b)},
                result,
            )

    def test_unmatched_pair(self):
        with (
            patch("pitch_preview.loudness", return_value={"lufs": -20, "dbtp": -4}),
            patch(
                "pitch_preview.matched_previews",
                side_effect=ValueError("Preview loudness mismatch"),
            ),
        ):
            result = pitch_preview(str(self.a), str(self.b))
        self.assertEqual(result["status"], "unchanged")
        self.assertIn("loudness", result["reason"])
        self.assertFalse((Path(result["folder"]) / "Pitch").exists())

    def test_peak_rejected(self):
        with patch("pitch_preview.loudness", return_value={"lufs": -20, "dbtp": -0.4}):
            result = pitch_preview(str(self.a), str(self.b))
        self.assertEqual(result["status"], "unchanged")
        self.assertIn("peak", result["reason"])
        self.assertFalse((Path(result["folder"]) / "Pitch").exists())

    @unittest.skipUnless(MEDIA, "FFmpeg required")
    def test_worker(self):
        save(
            self.root / "Bed.wav",
            0.08 * np.sin(2 * np.pi * 810 * np.arange(96000) / 24000),
        )
        job = jobs.enqueue_production("Bed.wav", vocal="Lead.wav", guide="Guide.wav")[
            "job"
        ]
        self.assertTrue(jobs.worker())
        status = jobs.review_status(job)
        self.assertEqual(status["state"], "complete", status)
        result = jobs.review_result(job)
        preview = result["pitch_preview"]
        self.assertEqual(preview["status"], "preview")
        folder = Path(result["report"]).parent
        self.assertIn("Pitch/Alternative.wav", Path(result["report"]).read_text())
        self.assertIn("Timing/Alternative.wav", Path(result["report"]).read_text())
        self.assertEqual(result["timing_preview"]["edits"][0]["after_ms"], 40)
        from listening import (
            blind_choice,
            enqueue_vocal_choice,
            listening_history,
            vocal_edit_comparison,
            vocal_revision_comparison,
        )

        for edit in ("pitch", "timing"):
            ctx = result[edit + "_preview"]["context"]
            self.assertEqual(ctx["status"], "preview", ctx)
            a, b = (ctx["previews"][key] for key in "AB")
            self.assertLessEqual(abs(a["lufs"] - b["lufs"]), 0.2)
            path = edit.title() + "/Context/B.wav"
            self.assertIn(path, Path(result["report"]).read_text())
            with patch("listening.secrets.randbelow", return_value=1):
                trial = vocal_edit_comparison(job, edit)
            self.assertNotIn("vocal_choice", listening_history()[0])
            with self.assertRaisesRegex(ValueError, "explicit"):
                enqueue_vocal_choice(trial["trial"])
            self.assertTrue(Path(trial["player"]).is_file())
            self.assertNotIn("order", trial)
            audio = folder / path
            data = audio.read_bytes()
            audio.write_bytes(b"changed")
            with self.assertRaisesRegex(ValueError, "comparison audio changed"):
                vocal_edit_comparison(job, edit)
            audio.write_bytes(data)
            vote = blind_choice(
                trial["trial"], "A" if edit == "pitch" else "B", "synthetic test only"
            )
            if edit == "pitch":
                self.assertEqual(vote["vocal_choice"], "pitch")
                selected = trial["trial"]
            else:
                self.assertEqual(vote["vocal_choice"], "original")
                with self.assertRaisesRegex(ValueError, "preferred the original"):
                    enqueue_vocal_choice(trial["trial"])
        jobs.save_preference("vocal_chain", "dry")
        child = enqueue_vocal_choice(selected)["job"]
        self.assertEqual(child, enqueue_vocal_choice(selected)["job"])
        self.assertTrue(jobs.worker())
        revision = jobs.review_result(child)
        self.assertEqual(enqueue_vocal_choice(selected)["job"], child)
        self.assertEqual(revision["vocal_revision"]["parent_job"], job)
        self.assertEqual(revision["vocal_policy"]["mode"], "adaptive")
        self.assertEqual(
            revision["input_backups"]["vocal"], preview["alternative_sha256"]
        )
        self.assertNotIn("guide", revision["input_backups"])
        self.assertNotIn("pitch_preview", revision)
        self.assertIn(selected, Path(revision["report"]).read_text())
        self.assertFalse(revision["release_approved"])
        guard = revision["revision_check"]
        revision_root = Path(revision["report"]).parent
        previous = revision_root / "Revision/Parent.wav"
        self.assertEqual(jobs.digest(previous), jobs.digest(Path(result["retained"])))
        self.assertEqual(
            revision["retained"],
            str(previous) if guard["keep_parent"] else guard["local_mix"],
        )
        self.assertIn("Revision/B.wav", Path(revision["report"]).read_text())
        self.assertTrue(Path(vocal_revision_comparison(child)["player"]).is_file())
        self.assertEqual(jobs.review_result(job)["retained"], result["retained"])
        previous.write_bytes(b"modified")
        with self.assertRaisesRegex(ValueError, "Revision comparison audio changed"):
            jobs.review_result(child)
        self.assertEqual(jobs.review_result(job)["retained"], result["retained"])
        with self.assertRaisesRegex(ValueError, "pitch or timing"):
            vocal_edit_comparison(job, "../guide")
        timing = folder / "Timing/Alternative.wav"
        original_copy = timing.read_bytes()
        timing.write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "Timing audio changed"):
            jobs.review_result(job)
        timing.write_bytes(original_copy)
        _, original = wavfile.read(self.a)
        _, stem = wavfile.read(folder / "Lead.wav")
        np.testing.assert_allclose(stem / 2**31, original / 2**15, atol=1e-6)
        (folder / "Pitch/Alternative.wav").write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "Pitch preview changed"):
            jobs.review_result(job)
        with self.assertRaisesRegex(ValueError, "Pitch preview changed"):
            enqueue_vocal_choice(selected)


@unittest.skipUnless(MEDIA, "FFmpeg required")
class PitchTransport(unittest.IsolatedAsyncioTestCase):
    async def test_call(self):
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client

        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        save(root / "Guide.wav", tone())
        save(root / "Lead.wav", tone(215))
        config = StdioServerParameters(
            command=sys.executable,
            args=[str(Path(__file__).resolve().with_name("studio.py"))],
            env={**os.environ, "HOME": str(root), "LGMS_AUDIO_ROOT": str(root)},
        )
        async with stdio_client(config) as streams, ClientSession(*streams) as client:
            await client.initialize()
            result = await client.call_tool(
                "pitch_preview", {"source": "Lead.wav", "guide": "Guide.wav"}
            )
            self.assertFalse(result.isError, result.content)
            info = result.structuredContent or json.loads(result.content[0].text)
            self.assertEqual(info["status"], "preview")
            self.assertTrue((Path(info["folder"]) / "Pitch/Alternative.wav").is_file())
            self.assertFalse(info["applied_to_mix"])
