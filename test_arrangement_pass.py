"""Simulated Mac UI. Exercise real saved edits, local renders and queue checks."""

import asyncio
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
from scipy.io import wavfile

import editable
import jobs
import studio
from acceptance import check_mixer_evidence, inspect_actions
from engineering import render_audio
from test_editable import DATA, prepared


@unittest.skipUnless(
    all(shutil.which(p) for p in ("ffmpeg", "ffprobe", "node")), "Media tools required"
)
class ArrangementPass(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(
            patch.dict(os.environ, HOME=str(self.root), LGMS_AUDIO_ROOT=str(self.root))
        )
        self.source = self.root / "Test.band"
        (self.source / DATA).parent.mkdir(parents=True)
        (self.source / DATA).write_bytes(prepared())
        self.tools = [
            "gb_open_project",
            "gb_export_song",
            "gb_save_project",
            "gb_close_project",
        ]
        self.enterContext(
            patch.object(
                studio,
                "providers",
                return_value={"visualfart": {"allowed_tools": self.tools}},
            )
        )
        self.active = None
        self.opens = []
        self.failure = ""
        self.enterContext(
            patch.object(studio, "front", side_effect=lambda: self.active)
        )
        self.enterContext(
            patch.object(
                editable,
                "require_saved",
                side_effect=lambda w: self.assertEqual(w, self.active),
            )
        )
        self.enterContext(patch.object(studio, "request", side_effect=self.provider))
        t = np.arange(72000) / 24000
        for index, hz in enumerate((440, 660)):
            wavfile.write(
                self.root / f"{index}.wav",
                24000,
                (3600 * np.sin(2 * np.pi * t * hz)).astype("int16"),
            )

    async def provider(self, provider, tool, args):
        self.assertTrue(studio.gate.locked())
        self.assertEqual(provider, "visualfart")
        if tool == "gb_open_project":
            self.active = Path(args["path"])
            self.assertNotEqual(self.active, self.source)
            self.assertEqual(self.active.name, "Edit.band")
            self.opens.append(self.active)
        elif tool == "gb_close_project":
            self.assertFalse(args["discardChanges"])
            self.active = None
        elif tool == "gb_save_project":
            if self.failure == "drift":
                (self.active / "unexpected").write_bytes(b"changed")
        elif tool == "gb_export_song":
            changed = (self.active / DATA).read_bytes() != prepared()
            source = "1.wav" if changed and self.failure != "same" else "0.wav"
            await asyncio.to_thread(
                render_audio,
                source,
                str(self.active.parent / (args["filename"] + ".aiff")),
            )
        else:
            self.fail(tool)
        return {"isError": False}

    async def production(self):
        return await studio.project_arrangement_pass(
            "Test.band", 1, ["Bass", "Pluck", "Drums"], "driving"
        )

    async def test_frozen_preferences_on_arrangement(self):
        jobs.save_preference("style", "fixture")
        args = ("Test.band", 1, ["Bass"], "sparse")
        result = await studio.project_arrangement_pass(
            *args, request_id="learn-arrange", learn_mastering=True
        )
        with jobs.database() as db:
            row = jobs.get(db, result["job"])
        prefs = jobs.production_spec(row)["preferences"]
        self.assertEqual(prefs["mastering_policy"]["loudnorm"]["style"], "fixture")
        with self.assertRaisesRegex(ValueError, "different instructions"):
            await studio.project_arrangement_pass(*args, request_id="learn-arrange")
        self.assertEqual(len(self.opens), 3)

    async def test_request_replay(self):
        args = ("Test.band", 1, ["Bass", "Pluck", "Drums"], "driving")
        result = await studio.project_arrangement_pass(*args, request_id="arrange-1")
        with patch.object(studio, "request", side_effect=AssertionError("unexpected replay")):
            recovered = await studio.project_arrangement_pass(*args, request_id="arrange-1")
            self.assertTrue(recovered["existing"])
            self.assertEqual(result["job"], recovered["job"])
            self.assertEqual(len(self.opens), 3)
            with self.assertRaisesRegex(ValueError, "different instructions"):
                await studio.project_arrangement_pass(*args, target_lufs=-18, request_id="arrange-1")
            with self.assertRaisesRegex(ValueError, "different instructions"):
                await studio.project_arrangement_pass(*args, allow_arpeggios=True, request_id="arrange-1")
            with self.assertRaisesRegex(ValueError, "different instructions"):
                await studio.project_mix_pass("Test.band", [], request_id="arrange-1")

    async def test_workflow(self):
        result = await studio.project_arrangement_pass(
            "Test.band", 1, ["Bass", "Pluck", "Drums"], "driving", request_id="completed"
        )
        self.assertEqual(len(self.opens), 3)
        self.assertNotEqual(self.opens[0], self.opens[1])
        self.assertEqual(self.opens[1], self.opens[2])
        self.assertEqual((self.source / DATA).read_bytes(), prepared())
        self.assertEqual((Path(result["backup"]) / DATA).read_bytes(), prepared())
        self.assertTrue(result["reopened_and_exported"])
        self.assertFalse(result["garageband_verified"])
        inspect_actions(self.active)
        self.assertTrue(await asyncio.to_thread(jobs.worker))
        recovered = studio.project_pass_status(result["working"])
        self.assertEqual(recovered["job"], result["job"])
        self.assertEqual(recovered["next"], "review_result")
        self.assertTrue(recovered["inputs_verified"])
        status = jobs.review_status(result["job"])
        self.assertEqual(status["state"], "complete", status)
        review = jobs.review_result(result["job"])
        self.assertNotIn("mixer", review)
        self.assertEqual(review["arrangement"]["slots"], result["slots"])
        check_mixer_evidence(
            self.active, review, Path(result["baseline"]), result["working_sha256"]
        )
        page = Path(review["report"]).read_text()
        self.assertIn("Experimental arrangement", page)
        restored = await asyncio.to_thread(
            studio.restore_delivery_project, job=result["job"], version="edited"
        )
        self.assertEqual(restored["sha256"], result["working_sha256"])
        self.assertEqual(
            (Path(restored["working"]) / DATA).read_bytes(),
            (self.active / DATA).read_bytes(),
        )
        self.assertIn("Track 4 · Drums", page)
        self.assertNotIn("slider positions", page)
        trial = await asyncio.to_thread(studio.mixer_comparison, result["job"])
        self.assertTrue(Path(trial["player"]).is_file())
        self.assertNotIn("mapping", trial)
        Path(result["journal"]).rename(self.root / "ArchivedJournal.jsonl")
        Path(result["edited"]).rename(self.root / "MovedExport.wav")
        offline = studio.project_pass_status(request_id="completed")
        self.assertEqual(offline["job"], result["job"])
        self.assertEqual(offline["kind"], "arrangement")
        self.assertFalse(offline["inputs_verified"])
        self.assertEqual(offline["next"], "verify_delivery")
        self.assertEqual(
            offline["recorded_manifest_sha256"], status["recorded_manifest_sha256"]
        )
        self.assertEqual(len(self.opens), 3)

    async def test_preflight(self):
        self.tools.remove("gb_export_song")
        with self.assertRaisesRegex(ValueError, "permissions"):
            await self.production()
        self.tools.append("gb_export_song")
        jobs.stop_reviews()
        with self.assertRaisesRegex(RuntimeError, "stopped"):
            await self.production()
        self.assertFalse((self.root / "LGMS-Sessions").exists())

    async def test_drift(self):
        self.failure = "drift"
        with self.assertRaisesRegex(RuntimeError, "changed"):
            await self.production()
        self.assertFalse(jobs.review_status()["jobs"])
        self.assertEqual(len(self.opens), 2)

    async def test_identical(self):
        self.failure = "same"
        with self.assertRaisesRegex(RuntimeError, "Identical"):
            await self.production()
        self.assertFalse(jobs.review_status()["jobs"])
