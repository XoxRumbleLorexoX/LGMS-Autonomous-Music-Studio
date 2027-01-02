"""Only synthetic local PCM and temporary worker databases."""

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
from bounce import digest
from delivery_inventory import verify_delivery
from stem_session import mix_stems, verify_stem_session
from test_recovery import CRASH


@unittest.skipUnless(
    shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg required"
)
class StemQueue(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(
            patch.dict(os.environ, HOME=str(self.root), LGMS_AUDIO_ROOT=str(self.root))
        )
        names = ["One.wav", "Two.wav", "Three.wav"]
        for i, name in enumerate(names):
            x = np.arange(72000) / 24000
            wavfile.write(
                self.root / name,
                24000,
                (2500 * np.sin(2 * np.pi * (230 + 220 * i) * x)).astype(np.int16),
            )
        self.version = mix_stems(
            names, edits=[{"track": 2, "balance": 0.3, "automation": [[0, -1], [2, 1]]}]
        )
        self.file = Path(self.version["session"])
        self.before = {p.name: digest(p) for p in self.file.parent.iterdir()}

    def enqueue(self):
        return jobs.enqueue_production(
            str(self.file), expected_session_sha256=self.version["session_sha256"]
        )["job"]

    def test_recover_and_move(self):
        job = self.enqueue()
        self.assertEqual(job, self.enqueue())
        with jobs.database() as db:
            db.execute("UPDATE jobs SET attempts=1 WHERE id=?", (job,))
            jobs.mark(db, job, "running", "preflight")
        proc = subprocess.run(
            [sys.executable, "-c", CRASH, job, ""],
            cwd=Path(jobs.__file__).parent,
            start_new_session=True,
            timeout=150,
            check=False,
        )
        self.assertEqual(proc.returncode, 79)
        first = Path(jobs.review_status(job)["folder"])
        self.assertTrue((first / "Editable/MixSession.json").is_file())
        self.assertTrue(jobs.worker())
        status = jobs.review_status(job)
        self.assertEqual(status["state"], "complete", status)
        self.assertEqual(status["attempts"], 2)
        self.assertEqual(sum(h["stage"] == "master" for h in status["history"]), 1)
        result = jobs.review_result(job)
        root = Path(result["report"]).parent
        self.assertTrue(result["recovered_from_master"])
        self.assertIn(
            'href="Editable/MixSession.json"', Path(result["report"]).read_text()
        )
        self.assertEqual(
            self.before, {p.name: digest(p) for p in self.file.parent.iterdir()}
        )
        self.assertEqual(
            self.before, {p.name: digest(p) for p in (root / "Editable").iterdir()}
        )
        moved = root.rename(self.root / "Moved")
        self.file.parent.rename(self.root / "Offline")
        receipt = verify_delivery(str(moved), result["delivery"]["manifest_sha256"])
        self.assertEqual(len(receipt["stems"]), 3)
        self.assertEqual(receipt["stem_replay_error"], 0)
        session = moved / receipt["stem_session"]
        self.assertTrue(
            verify_stem_session(str(session), self.version["session_sha256"])[
                "verified"
            ]
        )
        self.assertEqual(
            mix_stems(session=str(session))["mix_sha256"], self.version["mix_sha256"]
        )
        (moved / receipt["stems"][0]).write_bytes(b"tampered")
        with self.assertRaisesRegex(ValueError, "checksum mismatch"):
            verify_delivery(str(moved))

    def test_processed_pair(self):
        from stem_session import production_session

        for name, src in (("Backing.wav", "One.wav"), ("Lead.wav", "Two.wav")):
            samples = wavfile.read(self.root / src)[1].astype(np.int32) * 65536
            wavfile.write(self.root / name, 24000, samples)
        samples = sum(
            wavfile.read(self.root / f)[1] for f in ("Backing.wav", "Lead.wav")
        )
        wavfile.write(self.root / "VocalMix.wav", 24000, samples)
        sha = production_session(self.root)
        job = jobs.enqueue_production("MixSession.json", expected_session_sha256=sha)[
            "job"
        ]
        self.assertTrue(jobs.worker())
        status = jobs.review_status(job)
        self.assertEqual(status["state"], "complete", status)
        receipt = jobs.review_result(job)["delivery"]
        self.assertEqual(
            receipt["stems"], ["Editable/Backing.wav", "Editable/Lead.wav"]
        )
        self.assertEqual(receipt["stem_session_sha256"], sha)
        self.assertEqual(receipt["stem_replay_error"], 0)

    def test_stale_submission(self):
        with self.assertRaisesRegex(ValueError, "checksum"):
            jobs.enqueue_production(str(self.file), expected_session_sha256="wrong")
        with self.assertRaisesRegex(ValueError, "separate vocal"):
            jobs.enqueue_production(str(self.file), vocal="One.wav")
        job = self.enqueue()
        self.file.write_bytes(self.file.read_bytes() + b" ")
        self.assertTrue(jobs.worker())
        self.assertEqual(jobs.review_status(job)["state"], "failed")
        self.assertFalse(list(self.root.glob("LGMS-Pass-*")))

    def test_changed_stem(self):
        job = self.enqueue()
        (self.file.parent / "Stem-02.wav").write_bytes(b"changed")
        self.assertTrue(jobs.worker())
        status = jobs.review_status(job)
        self.assertEqual(status["state"], "failed")
        self.assertNotIn("master", [h["stage"] for h in status["history"]])

    def test_invalid_mix_controls(self):
        data = json.loads(self.file.read_text())
        data["tracks"][0]["controls"]["mute"] = True
        self.file.write_text(json.dumps(data))
        job = jobs.enqueue_production(str(self.file))["job"]
        self.assertTrue(jobs.worker())
        status = jobs.review_status(job)
        self.assertEqual(status["state"], "failed")
        self.assertNotIn("master", [h["stage"] for h in status["history"]])


@unittest.skipUnless(
    shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg required"
)
class Transport(unittest.IsolatedAsyncioTestCase):
    async def test_mcp_production(self):
        import asyncio

        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client

        from desktop import package

        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(
            patch.dict(os.environ, HOME=str(root), LGMS_AUDIO_ROOT=str(root))
        )
        t = np.arange(96000) / 24000
        for name, hz in (("A", 390), ("B", 760), ("Ref", 512)):
            wavfile.write(
                root / (name + ".wav"),
                24000,
                (3000 * np.sin(2 * np.pi * t * hz)).astype(np.int16),
            )
        _, config = package(root, "lgms-studio-mac")
        async with (
            stdio_client(StdioServerParameters(**config)) as streams,
            ClientSession(*streams) as client,
        ):
            await client.initialize()

            async def invoke(name, **kwargs):
                reply = await client.call_tool(name, kwargs)
                self.assertFalse(reply.isError, reply.content)
                return reply.structuredContent or json.loads(reply.content[0].text)

            history = await invoke("balance_preferences")
            self.assertEqual(history["trial_ids"], [])
            self.assertEqual(history["maximum_cut_db"], 2.5)
            session = await invoke("mix_stems", sources=["A.wav", "B.wav"])
            job = (
                await invoke(
                    "enqueue_production",
                    source=session["session"],
                    expected_session_sha256=session["session_sha256"],
                    reference="Ref.wav",
                    auto_balance=[2, 1],
                    learn_balance=True,
                )
            )["job"]
            self.assertTrue(await asyncio.to_thread(jobs.worker))
            status = await invoke("review_status", job=job)
            self.assertEqual(status["state"], "complete", status)
            self.assertEqual(status["auto_balance"]["state"], "pending")
            self.assertTrue(await asyncio.to_thread(jobs.worker))
            info = await invoke("review_result", job=job)
            self.assertEqual(info["auto_balance"]["state"], "skipped")
            review = await invoke(
                "stem_balance_review", job=job, lead_track=2, backing_track=1
            )
            local = await invoke(
                "stem_balance_review",
                job=job,
                lead_track=2,
                backing_track=1,
                section_automation=True,
                enqueue=True,
            )
            self.assertTrue(local["section_automation"])
            self.assertEqual(local["edits"], [])
            self.assertNotIn("job", local)
            self.assertEqual(review["status"], "skipped")
            self.assertEqual(review["session_sha256"], session["session_sha256"])
            receipt = info["delivery"]
            self.assertEqual(receipt["stem_session_sha256"], session["session_sha256"])
            self.assertEqual(
                receipt["stems"], ["Editable/Stem-01.wav", "Editable/Stem-02.wav"]
            )
            self.assertIn("reference", info["input_backups"])
            verification = await invoke(
                "verify_delivery",
                folder=status["folder"],
                expected_sha256=receipt["manifest_sha256"],
            )
            self.assertEqual(verification["stem_replay_error"], 0.0)
            self.assertFalse(verification["release_approved"])

            pinned = await invoke("verify_delivery", job=job)
            self.assertTrue(pinned["worker_hash_checked"])
            moved = Path(status["folder"]).rename(root / "Archived")
            Path(session["session"]).parent.rename(root / "Offline")
            (root / "Ref.wav").rename(root / "FormerReference.wav")
            from input_copies import restore_inputs

            with self.assertRaisesRegex(ValueError, "conflicts"):
                verify_delivery(str(moved), "0" * 64, job=job)
            with self.assertRaisesRegex(ValueError, "manifest changed"):
                raw = (moved / "Production.json").read_bytes()
                (moved / "Production.json").write_bytes(raw + b" ")
                restore_inputs(job, "Archived", True)
            self.assertFalse(list(root.glob("LGMS-Restored-*")))
            (moved / "Production.json").write_bytes(raw)
            checked = await invoke("verify_delivery", folder="Archived", job=job)
            self.assertFalse(checked["original_sources_checked"])
            self.assertTrue(checked["worker_hash_checked"])
            restored = await invoke(
                "restore_inputs",
                job=job,
                delivery_folder="Archived",
                include_session=True,
            )
            self.assertEqual(restored["manifest_sha256"], receipt["manifest_sha256"])
            self.assertEqual(restored["session_sha256"], session["session_sha256"])
            self.assertEqual(restored["sha256"], info["input_backups"])
            self.assertFalse(restored["release_approved"])
            self.assertFalse(
                Path(restored["session"]).samefile(moved / receipt["stem_session"])
            )
            moved.rename(root / "ArchivedAgain")
            replay = await invoke(
                "verify_stem_session",
                session=restored["session"],
                expected_sha256=restored["session_sha256"],
            )
            self.assertEqual(replay["maximum_sample_error"], 0)
            self.assertEqual(
                (await invoke("review_status", job=job))["folder"], status["folder"]
            )
