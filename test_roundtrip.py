import asyncio
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
from scipy.io import wavfile

import jobs
import roundtrip
import studio
from acceptance import check_mixer_evidence, inspect_actions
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
            if self.edits and self.failure == "inverted":
                rate, samples = wavfile.read(self.root / "tone.wav")
                wavfile.write(self.root / "inverted.wav", rate, -samples)
            await asyncio.to_thread(
                render_audio,
                "inverted.wav"
                if self.edits and self.failure == "inverted"
                else "tone.wav",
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

    async def test_personal_project_hold_and_blind_comparison(self):
        from test_peak_control import write24
        from engineering import loudness

        rate = 24000
        tone = 0.08 * np.sin(np.arange(rate * 4) * 2 * np.pi * 440 / rate)
        tone[rate] = 0.45
        write24(self.root / "tone.wav", tone[:, None], rate)
        meter = loudness("tone.wav")
        jobs.save_preference("style", "Fixture")
        args = dict(project="test.band", request_id="personal-project", learn_mastering=True,
                    target_lufs=meter["lufs"] - meter["dbtp"] + 0.5)

        def simulated(processor, style):
            self.assertEqual(self.opens, 0)
            return dict(style=style.casefold(), processor=processor, recommendation="premaster",
                        counts=dict(premaster=3, render=0, tie=0, neither=0),
                        trial_ids=["simulated-1", "simulated-2", "simulated-3"])

        with (patch.object(studio, "inspect_project", return_value={}),
              patch("listening.mastering_preferences", side_effect=simulated)):
            result = await studio.project_production_pass(**args)
        self.assertTrue(result["audition"]["personal_hold"])
        self.assertTrue(result["production"]["personal_hold"])
        self.assertEqual(Path(result["production"]["retained"]).name, "Premaster.wav")
        jobs.save_preference("style", "different")
        with patch.object(studio, "freeze_mastering", side_effect=AssertionError("replayed")):
            status = await studio.project_production_pass(**args)
            self.assertTrue(status["completed"])
            with self.assertRaisesRegex(ValueError, "different instructions"):
                await studio.project_production_pass(**{**args, "learn_mastering": False})
        self.assertEqual(self.opens, 1)
        pair = studio.mastering_comparison(export_request_id=args["request_id"])
        self.assertNotIn("mapping", pair)
        vote = studio.blind_choice(pair["trial"], "tie", "simulated")
        self.assertTrue(vote["learning_eligible"])
        self.assertEqual(studio.mastering_preferences("linked peaks", "fixture")["counts"]["tie"], 1)
        self.assertEqual(studio.mastering_preferences("linked peaks")["counts"]["tie"], 0)

    async def test_preexisting_stop_blocks_direct_exports(self):
        jobs.stop_reviews()
        with patch.object(studio, "request", side_effect=AssertionError("unexpected provider")):
            for call, args in (
                (studio.project_audition, ("test.band",)),
                (studio.project_production_pass, ("test.band",)),
                (studio.export_master, ("missing.band",)),
            ):
                with self.assertRaisesRegex(RuntimeError, "stopped"):
                    await call(*args)
                with self.assertRaisesRegex(RuntimeError, "stopped"):
                    await call(*args, request_id="blocked")
        self.assertFalse(studio.export_request_status("blocked")["found"])
        self.assertFalse((self.root / "LGMS-Sessions").exists())

    async def test_stop_after_open_survives_local_reset(self):
        async def interrupted(provider, tool, args):
            self.assertEqual(tool, "gb_open_project")
            result = await self.provider(provider, tool, args)
            jobs.stop_reviews()
            with jobs.database() as db:
                db.execute("DELETE FROM settings WHERE key='stop'")
            return result

        with (patch.object(studio, "request", side_effect=interrupted),
              patch.object(studio, "inspect_project", return_value={}),
              self.assertRaisesRegex(RuntimeError, "stopped before gb_export_song")):
            await studio.project_audition("test.band", request_id="open-stop")
        self.assertFalse(jobs.queue_health()["emergency_stop"])
        receipt = await studio.project_audition("test.band", request_id="open-stop")
        self.assertEqual(receipt["stage"], "dispatch_pending")
        self.assertEqual(receipt["stopped_before"], "gb_export_song")
        self.assertFalse(receipt["completed"])
        self.assertTrue(receipt["evidence_intact"])
        self.assertEqual(self.opens, 1)
        self.assertFalse(list(self.active.parent.glob("*.aiff")))
        # Only a new, separate request can run after a reset.
        result = await studio.export_master(str(self.active), request_id="new-request")
        self.assertTrue(Path(result["master"]["output"]).is_file())

    async def test_stop_after_export_keeps_bounce(self):
        async def stop_at_export(provider, tool, args):
            result = await self.provider(provider, tool, args)
            if tool == "gb_export_song":
                jobs.stop_reviews()
            return result

        with (patch.object(studio, "request", side_effect=stop_at_export),
              patch.object(studio, "inspect_project", return_value={}),
              patch.object(studio, "_audition", side_effect=AssertionError("unexpected render")),
              self.assertRaisesRegex(RuntimeError, "stopped before review input")):
            await studio.project_production_pass("test.band", request_id="review-stop")
        receipt = await studio.project_production_pass("test.band", request_id="review-stop")
        self.assertEqual(receipt["stage"], "bounce_saved")
        self.assertEqual(receipt["stopped_before"], "review input")
        self.assertTrue(receipt["evidence_intact"])
        self.assertEqual(len(receipt["files"]), 1)
        self.assertEqual(jobs.digest(Path(next(iter(receipt["files"])))), next(iter(receipt["files"].values())))
        self.assertEqual((self.src / "Data").read_text(), "original")

    async def test_stop_during_master_verification(self):
        import bounce
        measure = bounce.loudness

        def stop_before_delivery(path):
            measured = measure(path)
            jobs.stop_reviews()
            return measured

        work = studio.snapshot("test.band")["working"]
        self.active = Path(work)
        with (patch.object(bounce, "loudness", side_effect=stop_before_delivery),
              self.assertRaisesRegex(RuntimeError, "stopped before master delivery")):
            await studio.export_master(work, request_id="delivery-stop")
        receipt = studio.export_request_status("delivery-stop")
        self.assertEqual(receipt["stage"], "bounce_saved")
        self.assertEqual(receipt["stopped_before"], "master delivery")
        self.assertFalse(list(self.active.parent.glob("*-master.wav")))
        self.assertTrue(receipt["evidence_intact"])

    async def test_stop_between_mixer_readback_and_write(self):
        reads = 0

        async def stop_on_second_read(provider, tool, args):
            nonlocal reads
            result = await self.provider(provider, tool, args)
            if tool == "set_mix" and not args["tracks"]:
                reads += 1
                if reads == 2:
                    jobs.stop_reviews()
            return result

        with (patch.object(studio, "request", side_effect=stop_on_second_read),
              self.assertRaisesRegex(RuntimeError, "stopped")):
            await studio.project_mix_pass("test.band", self.tracks, request_id="stop-mix-read")
        self.assertEqual(reads, 2)
        self.assertEqual(self.edits, 0)
        self.assertEqual((self.src / "Data").read_text(), "original")

    async def test_mixer_stops_after_baseline(self):
        async def stop_after_export(provider, tool, args):
            result = await self.provider(provider, tool, args)
            if tool == "gb_export_song":
                jobs.stop_reviews()
            return result

        with (patch.object(studio, "request", side_effect=stop_after_export),
              self.assertRaisesRegex(RuntimeError, "stopped")):
            await studio.project_mix_pass("test.band", self.tracks, request_id="stop-1")
        self.assertEqual(self.edits, 0)
        self.assertEqual(self.opens, 1)
        self.assertEqual((self.src / "Data").read_text(), "original")
        self.assertFalse((self.active.parent / "Edited.wav").exists())
        self.assertTrue(jobs.queue_health()["emergency_stop"])

    async def test_mixer_preferences_before_provider(self):
        jobs.save_preference("style", "initial")
        async def change_style(provider, tool, args):
            if tool == "gb_open_project":
                jobs.save_preference("style", "later")
            return await self.provider(provider, tool, args)

        with patch.object(studio, "request", side_effect=change_style):
            result = await studio.project_mix_pass("test.band", self.tracks, learn_mastering=True)
        with jobs.database() as db:
            row = jobs.get(db, result["job"])
        prefs = jobs.production_spec(row)["preferences"]
        self.assertEqual(prefs["style"], "initial")
        self.assertEqual(prefs["mastering_policy"]["linked peaks"]["style"], "initial")
        self.assertTrue(await asyncio.to_thread(jobs.worker))
        self.assertFalse(jobs.review_result(result["job"])["personal_hold"])

    async def test_direct_production_retry(self):
        with patch.object(studio, "inspect_project", return_value={"regions": []}):
            result = await studio.project_production_pass("test.band", request_id="production-1")
        retry = await studio.project_production_pass("test.band", request_id="production-1")
        self.assertTrue(retry["completed"])
        self.assertIn(result["production"]["report"], retry["files"])
        self.assertEqual(self.opens, 1)
        with self.assertRaisesRegex(ValueError, "different instructions"):
            await studio.project_audition("test.band", request_id="production-1")
        Path(result["production"]["report"]).write_text("replaced")
        self.assertFalse(studio.export_request_status("production-1")["completed"])
        self.assertEqual((self.src / "Data").read_text(), "original")

    async def test_direct_sketch_interruption_and_moved_audio(self):
        with (patch.object(studio, "inspect_project", return_value={}),
              patch.object(studio, "project_sketch", side_effect=RuntimeError("sketch stopped")),
              self.assertRaisesRegex(RuntimeError, "sketch stopped")):
            await studio.project_production_pass(
                "test.band", arrangement_key="C major", request_id="sketch-1"
            )
        retry = await studio.project_production_pass(
            "test.band", arrangement_key="C major", request_id="sketch-1"
        )
        self.assertEqual(self.opens, 1)
        self.assertEqual(retry["stage"], "audio_saved")
        self.assertFalse(retry["completed"])
        self.assertTrue(retry["evidence_intact"])
        verified = studio.verify_delivery(export_request_id="sketch-1")
        self.assertTrue(verified["export_hash_checked"])
        self.assertFalse(verified["worker_hash_checked"])
        with self.assertRaises(ValueError):
            studio.verify_delivery(job="wrong", export_request_id="sketch-1")
        folder = Path(verified["manifest"]).parent
        archived = folder.rename(self.root / "archive")
        self.assertFalse(studio.export_request_status("sketch-1")["evidence_intact"])
        check = studio.verify_delivery(folder=str(archived), export_request_id="sketch-1")
        self.assertEqual(verified["manifest_sha256"], check["manifest_sha256"])
        with (archived / "Production.json").open("a") as stream:
            stream.write(" ")
        with self.assertRaisesRegex(ValueError, "manifest changed"):
            studio.verify_delivery(folder=str(archived), export_request_id="sketch-1")

    async def test_direct_review_checkpoint(self):
        with (patch.object(studio, "inspect_project", return_value={}),
              patch.object(studio, "_produce", side_effect=RuntimeError("failure")),
              self.assertRaisesRegex(RuntimeError, "failure")):
            await studio.project_production_pass("test.band", request_id="audio-1")
        status = studio.export_request_status("audio-1")
        self.assertEqual(status["stage"], "review_saved")
        self.assertFalse(status["completed"])
        self.assertTrue(status["evidence_intact"])
        self.assertIn("A.wav", [Path(p).name for p in status["files"]])
        trial = studio.mastering_comparison(export_request_id="audio-1")
        self.assertTrue(Path(trial["player"]).is_file())
        self.assertEqual(self.opens, 1)
        with self.assertRaises(ValueError):
            studio.verify_delivery(export_request_id="audio-1")

    async def test_direct_sketch_and_backups(self):
        from test_accompaniment import chords

        self.addAsyncCleanup(studio.shutdown)

        path = self.src / "Alternatives/000/ProjectData"
        path.parent.mkdir(parents=True)
        path.write_bytes(chords())
        with patch.object(studio, "inspect_project", return_value={"regions": []}):
            result = await studio.project_production_pass(
                "test.band", arrangement_key="C major", chord_region=1,
                feel="compare", request_id="sketch-2"
            )
        status = studio.export_request_status("sketch-2")
        self.assertTrue(status["completed"])
        sketch = result["arrangement"]["sketch"]
        for key in ("output", "alternative", "evidence"):
            self.assertIn(sketch[key], status["files"])
        production = Path(result["production"]["folder"])
        for file in [production / "Inputs/source.wav", production / "Review/B.wav",
                     Path(sketch["alternative"])]:
            saved = file.read_bytes()
            file.write_bytes(b"changed")
            self.assertFalse(studio.export_request_status("sketch-2")["completed"])
            file.write_bytes(saved)
            self.assertTrue(studio.export_request_status("sketch-2")["completed"])

    async def test_direct_audition_retry(self):
        with patch.object(studio, "inspect_project", return_value={}):
            result = await studio.project_audition("test.band", request_id="review-1")
        status = await studio.project_audition("test.band", request_id="review-1")
        self.assertTrue(status["completed"])
        self.assertEqual(status["working"], result["working"])
        self.assertEqual(self.opens, 1)
        (self.active / "Data").write_text("changed")
        self.assertFalse(studio.export_request_status("review-1")["evidence_intact"])

    async def test_direct_master_retry(self):
        work = studio.snapshot("test.band")["working"]
        self.active = Path(work)
        result = await studio.export_master(work, request_id="master-1")
        retry = await studio.export_master(work, request_id="master-1")
        self.assertTrue(retry["completed"])
        self.assertEqual(retry["files"][result["master"]["output"]],
                         result["master"]["output_sha256"])
        with self.assertRaisesRegex(ValueError, "different instructions"):
            await studio.export_master(work, -18, request_id="master-1")
        Path(result["bounce"]).write_bytes(b"altered")
        status = await studio.export_master(work, request_id="master-1")
        self.assertFalse(status["completed"])
        self.assertEqual(len(list(self.active.parent.glob("*.aiff"))), 1)

    async def test_master_comparison_from_direct_receipt(self):
        from test_peak_control import write24
        from engineering import loudness

        work = studio.snapshot("test.band")["working"]
        self.active = Path(work)
        rate = 24000
        signal = 0.08 * np.sin(np.arange(rate * 4) * 2 * np.pi * 440 / rate)
        signal[rate] = 0.45
        write24(self.root / "tone.wav", signal[:, None], rate)
        meter = loudness("tone.wav")
        target = meter["lufs"] - meter["dbtp"] + 0.5
        result = await studio.export_master(work, target, "direct-trial", learn_mastering=True)
        self.assertFalse(result["master"]["personal_hold"])
        with self.assertRaisesRegex(ValueError, "different instructions"):
            await studio.export_master(work, target, "direct-trial")
        pair = studio.mastering_comparison(export_request_id="direct-trial")
        vote = studio.blind_choice(pair["trial"], "tie", "simulated")
        self.assertEqual(vote["mastering_choice"], "tie")
        self.assertTrue(vote["learning_eligible"])
        self.assertEqual(studio.mastering_preferences("linked peaks")["counts"]["tie"], 1)
        with self.assertRaises(ValueError):
            studio.mastering_comparison(job="test", export_request_id="direct-trial")
        Path(result["master"]["output"]).write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "verified direct master"):
            studio.mastering_comparison(export_request_id="direct-trial")

    async def test_direct_master_hold_is_not_replayed(self):
        from critic import evaluate

        def hold(*args):
            decision = evaluate(*args)
            decision.update(promote=False, event_count=1, reasons=["inspect image"])
            return decision

        work = studio.snapshot("test.band")["working"]
        self.active = Path(work)
        with patch("selection.evaluate", side_effect=hold):
            result = await studio.export_master(work, request_id="held-master")
        self.assertIsNone(result["master"]["output"])
        self.assertFalse(list(self.active.parent.glob("*-master.wav")))
        status = await studio.export_master(work, request_id="held-master")
        self.assertEqual(status["stage"], "held")
        self.assertFalse(status["completed"])
        self.assertTrue(status["evidence_intact"])
        self.assertEqual(len(list(self.active.parent.glob("*.aiff"))), 1)
        preview = Path(result["master"]["review"]["folder"]) / "B.wav"
        self.assertIn(str(preview), status["files"])
        preview.write_bytes(b"changed")
        self.assertFalse(studio.export_request_status("held-master")["evidence_intact"])

    async def test_direct_export_interruption(self):
        work = studio.snapshot("test.band")["working"]
        self.active = Path(work)
        self.assertFalse(studio.export_request_status("missing")["found"])
        with patch.object(studio, "_dispatch", side_effect=asyncio.CancelledError):
            with self.assertRaises(asyncio.CancelledError):
                await studio.export_master(work, request_id="uncertain")
        retry = await studio.export_master(work, request_id="uncertain")
        self.assertEqual(retry["stage"], "dispatch_pending")
        self.assertFalse(retry["completed"])
        self.assertFalse(list(self.active.parent.glob("*.aiff")))
        with patch.object(studio, "master_bounce", side_effect=RuntimeError("interrupted")):
            with self.assertRaisesRegex(RuntimeError, "interrupted"):
                await studio.export_master(work, request_id="render-2")
        retry = await studio.export_master(work, request_id="render-2")
        self.assertEqual(retry["stage"], "bounce_saved")
        self.assertTrue(retry["evidence_intact"])
        self.assertFalse(retry["completed"])
        self.assertEqual(len(retry["files"]), 1)
        self.assertEqual(len(list(self.active.parent.glob("*.aiff"))), 1)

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
        review = jobs.review_result(result["job"])
        page = Path(review["report"]).read_text()
        original = Path(result["baseline"])
        edited = roundtrip.fingerprint(self.active)
        check_mixer_evidence(self.active, review, original, edited)
        with self.assertRaisesRegex(ValueError, "pre-edit"):
            check_mixer_evidence(self.active, review, Path(result["edited"]), edited)
        with self.assertRaisesRegex(ValueError, "working copy"):
            check_mixer_evidence(self.active, review, original, "changed")
        self.assertIn("Pre-edit GarageBand bounce", page)
        self.assertIn("volume 120 → 110", page)
        self.assertNotIn("Dry.wav", page)
        self.assertEqual(review["baseline"], result["baseline"])
        previews = review["whole_mix"]["previews"]
        self.assertLessEqual(abs(previews["A"]["lufs"] - previews["B"]["lufs"]), 0.2)
        self.assertEqual(review["mixer"]["before"], result["before"])
        trial = await asyncio.to_thread(studio.mixer_comparison, result["job"])
        self.assertNotIn("mapping", trial)
        self.assertTrue(Path(trial["player"]).is_file())
        with jobs.database() as db:
            entry = db.execute(
                "SELECT evidence,choice FROM listening WHERE id=?", (trial["trial"],)
            ).fetchone()
        self.assertIsNone(entry["choice"])
        self.assertEqual(
            json.loads(entry["evidence"])["sha"],
            [review["whole_mix"]["source_sha256"], review["selected_sha256"]],
        )
        (
            Path(review["report"]).parent / "OriginalComparison" / "Baseline.wav"
        ).write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "Whole mix"):
            jobs.review_result(result["job"])

    async def test_inverted_render_retains_baseline(self):
        self.failure = "inverted"
        result = await studio.project_mix_pass("test.band", self.tracks)
        self.assertTrue(await asyncio.to_thread(jobs.worker))
        review = jobs.review_result(result["job"])
        self.assertNotEqual(review["technical_status"], "pass")
        self.assertTrue(
            any(
                e["issue"] == "negative waveform correlation"
                for e in review["whole_mix"]["events"]
            )
        )
        page = Path(review["report"]).read_text()
        self.assertIn("0 s · channel 1 · negative waveform correlation", page)
        self.assertEqual(Path(review["retained"]).name, "Baseline.wav")
        self.assertEqual(review["playback"]["source"], "Baseline.wav")
        self.assertEqual(
            review["playback"]["source_sha256"], review["whole_mix"]["source_sha256"]
        )
        self.assertEqual(
            Path(review["retained"]).read_bytes(), Path(result["baseline"]).read_bytes()
        )
        self.assertFalse(review["release_approved"])
        self.assertIn("Editable GarageBand project", page)
        receipt = review["delivery"]
        self.assertTrue(receipt["editable_project_included"])
        self.assertEqual(receipt["garageband"]["retained"], "Backup.band")
        moved = Path(review["report"]).parent.rename(self.root / "Moved")
        self.src.rename(self.root / "offline.band")
        self.active.parent.rename(self.root / "old-session")
        restored = studio.restore_delivery_project("Moved", job=result["job"])
        self.assertEqual((Path(restored["working"]) / "Data").read_text(), "original")
        # A clean server with no access to the test worker database.
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client

        home = self.root / "fresh-home"
        home.mkdir()
        params = StdioServerParameters(
            command=sys.executable,
            args=[str(Path(studio.__file__).resolve())],
            env={**os.environ, "HOME": str(home), "LGMS_AUDIO_ROOT": str(self.root)},
        )
        async with stdio_client(params) as streams, ClientSession(*streams) as client:
            await client.initialize()
            reply = await client.call_tool(
                "restore_delivery_project",
                {
                    "folder": "Moved",
                    "expected_sha256": receipt["manifest_sha256"],
                    "version": "edited",
                },
            )
            self.assertFalse(reply.isError, reply.content)
            edited = reply.structuredContent or json.loads(reply.content[0].text)
            self.assertFalse(edited["garageband_opened"])
        self.assertNotEqual(edited["sha256"], restored["sha256"])
        self.assertEqual(edited["sha256"], review["mixer"]["working_sha256"])
        (Path(edited["working"]) / "Data").write_text("another edit")
        self.assertTrue(
            studio.verify_delivery("Moved", receipt["manifest_sha256"])[
                "editable_project_included"
            ]
        )
        with self.assertRaisesRegex(ValueError, "saved manifest hash"):
            studio.restore_delivery_project("Moved")
        (moved / "GarageBand" / "Edit.band" / "Data").write_text("damaged")
        with self.assertRaisesRegex(ValueError, "Changed archived"):
            studio.restore_delivery_project("Moved", receipt["manifest_sha256"])

    async def test_partial_project_delivery_recovery(self):
        result = await studio.project_mix_pass("test.band", self.tracks)
        job = result["job"]
        with jobs.database() as db:
            db.execute("UPDATE jobs SET attempts=1 WHERE id=?", (job,))
            jobs.mark(db, job, "running", "preflight")
        interrupt = """
import jobs,os,sys,project_delivery
save=project_delivery.save_projects
def crash(root,identity,checkpoint):
    def stop(stage):
        checkpoint(stage)
        if stage=="archive_edit":
            os._exit(79)
    save(root,identity,stop)
project_delivery.save_projects=crash
jobs.child(sys.argv[1],os.getppid())
"""
        run = await asyncio.to_thread(
            subprocess.run,
            [sys.executable, "-c", interrupt, job],
            cwd=Path(jobs.__file__).parent,
            start_new_session=True,
            timeout=180,
            check=False,
        )
        self.assertEqual(run.returncode, 79)
        old = Path(jobs.review_status(job)["folder"])
        saved = old / "GarageBand" / "Backup.band"
        self.assertTrue(saved.is_dir())
        self.assertFalse((old / "GarageBand" / "Edit.band").exists())
        self.assertTrue(await asyncio.to_thread(jobs.worker))
        review = jobs.review_result(job)
        self.assertTrue(review["recovered_from_master"])
        self.assertTrue(review["delivery"]["editable_project_included"])
        self.assertEqual(
            studio.verify_delivery(job=job)["garageband"],
            review["delivery"]["garageband"],
        )
        self.assertEqual((saved / "Data").read_text(), "original")
        self.assertFalse((old / "GarageBand" / "Edit.band").exists())
        self.assertEqual((self.opens, self.edits), (2, 1))

    async def test_disconnected_after_commit(self):
        def interrupted(*args):
            jobs.enqueue_mixer_revision(*args)
            raise asyncio.CancelledError()

        with (
            patch.object(roundtrip, "enqueue_mixer_revision", side_effect=interrupted),
            self.assertRaises(asyncio.CancelledError),
        ):
            await studio.project_mix_pass("test.band", self.tracks, request_id="lost-mix")
        recent = studio.project_pass_status()
        self.assertEqual(recent["working_copies"], [str(self.active)])
        journal = self.active.parent / "Mixer.jsonl"
        with journal.open("ab") as stream:
            stream.write(b'{"stage":"que')
        with patch.object(
            studio, "request", side_effect=AssertionError("unexpected replay")
        ):
            result = await studio.project_mix_pass("test.band", self.tracks, request_id="lost-mix")
            self.assertTrue(result["existing"])
            self.assertEqual(result["working"], str(self.active))
            self.assertEqual(result["handoff"], "recovered_from_queue")
            self.assertTrue(result["partial_journal_line"])
            self.assertTrue(result["project_pinned"])
            self.assertTrue(result["inputs_verified"])
            self.assertFalse(result["automatic_replay"])
            self.assertEqual(result["last_stage"], "queue_requested")
            self.assertEqual(result["provider_log"]["state"], "returned")
            self.assertEqual(
                [r["id"] for r in jobs.review_status()["jobs"]], [result["job"]]
            )
            jobs.control_review(result["job"], "cancel")
            self.assertEqual(
                studio.project_pass_status(request_id="lost-mix")["state"], "cancelled"
            )
            self.assertEqual((self.opens, self.edits), (2, 1))

    async def test_lost_journal_after_handoff(self):
        request_id = "lost-journal"
        first = await studio.project_mix_pass("test.band", self.tracks, request_id=request_id)
        journal = Path(first["journal"])
        journal.rename(self.root / "SavedJournal.jsonl")
        with patch.object(studio, "request", side_effect=AssertionError("unexpected replay")):
            status = await studio.project_mix_pass("test.band", self.tracks, request_id=request_id)
            self.assertTrue(status["journal_missing"])
            self.assertEqual(status["job"], first["job"])
            self.assertEqual(status["kind"], "mixer")
            self.assertEqual(status["handoff"], "recovered_from_queue")
            self.assertTrue(status["inputs_verified"])
            jobs.control_review(first["job"], "cancel")
            Path(first["edited"]).rename(self.root / "Offline.wav")
            status = studio.project_pass_status(request_id=request_id)
            self.assertEqual(status["state"], "cancelled")
            self.assertFalse(status["inputs_verified"])
            self.assertFalse(status["automatic_replay"])
            self.assertEqual((self.opens, self.edits), (2, 1))
            journal.symlink_to(self.root / "SavedJournal.jsonl")
            with self.assertRaisesRegex(ValueError, "Unsafe project journal"):
                studio.project_pass_status(request_id=request_id)

    async def test_changed_working_copy_blocks_worker(self):
        result = await studio.project_mix_pass("test.band", self.tracks)
        self.assertEqual(
            studio.project_pass_status(result["working"])["handoff"], "confirmed"
        )
        (self.active / "Data").write_text("changed after export")
        self.assertFalse(
            studio.project_pass_status(result["working"])["inputs_verified"]
        )
        self.assertTrue(await asyncio.to_thread(jobs.worker))
        self.assertEqual(jobs.review_status(result["job"])["state"], "failed")
        self.assertFalse(list(self.active.parent.glob("LGMS-Pass-*")))

    async def test_changed_snapshot_blocks_worker(self):
        result = await studio.project_mix_pass("test.band", self.tracks)
        path = self.active.parent / "snapshot.json"
        replacement = self.root / "replacement.band"
        shutil.copytree(self.src, replacement)
        record = json.loads(path.read_text())
        record["source"] = str(replacement)
        path.write_text(json.dumps(record))
        self.assertFalse(
            studio.project_pass_status(result["working"])["inputs_verified"]
        )
        self.assertTrue(await asyncio.to_thread(jobs.worker))
        self.assertEqual(jobs.review_status(result["job"])["state"], "failed")

    async def test_changed_baseline_before_worker(self):
        result = await studio.project_mix_pass("test.band", self.tracks)
        Path(result["baseline"]).write_bytes(b"changed")
        self.assertTrue(await asyncio.to_thread(jobs.worker))
        self.assertEqual(jobs.review_status(result["job"])["state"], "failed")
        self.assertFalse(list(self.active.parent.glob("LGMS-Pass-*")))

    async def test_request_before_journal(self):
        from projects import snapshot

        self.assertFalse(studio.project_pass_status(request_id="pending")["found"])
        work = snapshot("test.band")["working"]
        roundtrip._project_request("pending", "fixture", work)
        recovered = studio.project_pass_status(request_id="pending")
        self.assertTrue(recovered["existing"])
        self.assertEqual(recovered["handoff"], "unconfirmed")
        self.assertTrue(recovered["journal_missing"])
        self.assertIsNone(recovered["job"])
        self.assertFalse(recovered["inputs_verified"])
        self.assertFalse(recovered["automatic_replay"])
        with self.assertRaisesRegex(ValueError, "different instructions"):
            await studio.project_mix_pass("test.band", self.tracks, request_id="pending")
        self.assertEqual(self.opens, 0)

    async def test_reopen_drift(self):
        self.failure = "reopen"
        with self.assertRaisesRegex(RuntimeError, "differs after reopen"):
            await studio.project_mix_pass("test.band", self.tracks, request_id="drift")
        with patch.object(studio, "request", side_effect=AssertionError("unexpected replay")):
            status = await studio.project_mix_pass("test.band", self.tracks, request_id="drift")
        self.assertEqual(self.edits, 1)
        self.assertEqual(status["handoff"], "unconfirmed")
        self.assertIsNone(status["job"])
        self.assertFalse(jobs.review_status()["jobs"])

    async def test_unconfirmed_save(self):
        from projects import snapshot

        work = Path(snapshot(str(self.src))["working"])
        (work.parent / "Mixer.jsonl").write_text(
            json.dumps({"stage": "readback"}) + "\n"
        )
        log = work.parent / "actions.jsonl"
        log.write_text(
            json.dumps([0, "visualfart", "gb_save_project", "started"]) + "\n"
        )
        status = studio.project_pass_status(str(work))
        self.assertEqual(
            status["provider_log"], {"state": "uncertain", "tool": "gb_save_project"}
        )
        self.assertEqual(status["next"], "inspect_project_and_exports")
        self.assertFalse(jobs.review_status()["jobs"])
        self.assertEqual(self.opens, 0)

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
