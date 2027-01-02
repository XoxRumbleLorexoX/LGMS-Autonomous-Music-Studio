import asyncio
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
import roundtrip
import studio
from acceptance import inspect_actions
from engineering import render_audio


@unittest.skipUnless(
    all(shutil.which(k) for k in ("node", "ffprobe", "ffmpeg")), "media tools required"
)
class RoundTrip(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.enterContext(
            patch.dict(os.environ, HOME=tmp.name, LGMS_AUDIO_ROOT=str(self.root))
        )
        self.src = self.root / "test.band"
        self.src.mkdir()
        (self.src / "Data").write_text("original")
        self.mix = [{"name": "Test", "track": 1, "volume": 120, "pan": 64}]
        self.active = None
        self.opens = 0
        self.edits = 0
        self.failure = ""
        self.tracks = [{"track": 1, "volume": 110}]
        config = {
            "visualfart": {
                "allowed_tools": [
                    "gb_open_project",
                    "gb_save_project",
                    "gb_close_project",
                    "gb_export_song",
                ]
            },
            "yuta": {"allowed_tools": ["set_mix"]},
        }
        self.enterContext(patch.object(studio, "providers", return_value=config))
        self.enterContext(
            patch.object(studio, "front", side_effect=lambda: self.active)
        )
        self.enterContext(patch.object(studio, "request", side_effect=self.provider))
        self.enterContext(
            patch.object(
                roundtrip,
                "require_saved",
                side_effect=lambda work: self.assertEqual(work, self.active),
            )
        )
        wavfile.write(
            self.root / "tone.wav",
            24000,
            (3000 * np.sin(np.arange(72000) * 440 * 2 * np.pi / 24000)).astype("int16"),
        )

    async def provider(self, name, tool, args):
        if tool == "gb_open_project":
            self.active = Path(args["path"])
            self.assertNotEqual(self.active, self.src)
            self.opens += 1
            if self.opens == 2 and self.failure == "reopen":
                self.mix[0]["pan"] = 63
        elif tool == "gb_close_project":
            self.assertFalse(args["discardChanges"])
            self.active = None
        elif tool == "gb_save_project":
            (self.active / "Data").write_text(json.dumps(self.mix))
        elif tool == "gb_export_song":
            out = self.active.parent / (args["filename"] + ".aiff")
            await asyncio.to_thread(
                render_audio,
                "tone.wav",
                str(out),
                -3 if self.edits and self.failure != "identical" else 0,
            )
            if self.failure == "drift":
                self.mix[0]["volume"] = 122
        elif tool == "set_mix":
            if args["tracks"]:
                self.edits += 1
                self.mix[0].update(args["tracks"][0])
            return {"content": [{"text": json.dumps(self.mix)}]}
        else:
            self.fail(tool)
        return {"isError": False}

    async def test_roundtrip(self):
        result = await studio.project_mix_pass("test.band", self.tracks)
        self.assertEqual((self.opens, self.edits), (2, 1))
        self.assertTrue(result["reopened_verified"])
        self.assertEqual(result["before"][0]["volume"], 120)
        self.assertEqual(result["controls"][0]["volume"], 110)
        self.assertEqual((Path(result["backup"]) / "Data").read_text(), "original")
        self.assertEqual((self.src / "Data").read_text(), "original")
        inspect_actions(self.active)
        self.assertEqual(jobs.review_status(result["job"])["state"], "queued")
        self.assertTrue(await asyncio.to_thread(jobs.worker))
        self.assertTrue(Path(jobs.review_result(result["job"])["report"]).is_file())

    async def test_reopen_drift(self):
        self.failure = "reopen"
        with self.assertRaisesRegex(RuntimeError, "differs after reopen"):
            await studio.project_mix_pass("test.band", self.tracks)
        self.assertEqual(self.edits, 1)
        self.assertFalse(jobs.review_status()["jobs"])

    async def test_export_drift(self):
        self.failure = "drift"
        with self.assertRaisesRegex(RuntimeError, "No edit sent"):
            await studio.project_mix_pass("test.band", self.tracks)
        self.assertEqual(self.edits, 0)

    async def test_identical(self):
        self.failure = "identical"
        with self.assertRaisesRegex(RuntimeError, "identical PCM"):
            await studio.project_mix_pass("test.band", self.tracks)
        self.assertFalse(jobs.review_status()["jobs"])

    async def test_lock_and_stop(self):
        with (
            roundtrip.writer_lock(),
            self.assertRaisesRegex(RuntimeError, "Another LGMS"),
        ):
            await studio.project_mix_pass("test.band", self.tracks)
        jobs.stop_reviews()
        with self.assertRaisesRegex(RuntimeError, "stopped"):
            await studio.project_mix_pass("test.band", self.tracks)
        self.assertFalse((self.root / "LGMS-Sessions").exists())
