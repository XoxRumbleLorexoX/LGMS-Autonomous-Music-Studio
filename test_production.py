import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
from scipy.io import wavfile

from production import _levels, _vocal_mix, production_pass


class Production(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        env = patch.dict(os.environ, HOME=str(self.root), LGMS_AUDIO_ROOT=str(self.root))
        env.start()
        self.addCleanup(env.stop)
        self.rate = 24000
        t = np.arange(self.rate * 5) / self.rate
        self.x = 0.12 * np.sin(2 * np.pi * 1400 * t)
        self.y = 0.05 * np.sin(2 * np.pi * 1275 * t)
        self.y[: self.rate] = 0
        for name, x in (
            ("back", self.x),
            ("voice", self.y),
            ("ref", self.x + 0.2 * np.sin(2 * np.pi * 120 * t)),
        ):
            wavfile.write(
                self.root / (name + ".wav"), self.rate, (x * 32767).astype("int16")
            )

    def test_adaptive(self):
        out, report = _vocal_mix(
            np.column_stack((self.x, self.x)), self.y[:, None], self.rate
        )
        self.assertEqual(out.shape, (len(self.x), 2))
        np.testing.assert_allclose(out[:500, 0], self.x[:500], atol=1e-6)
        self.assertGreater(report["maximum_backing_reduction_db"], 0)
        self.assertLessEqual(report["maximum_backing_reduction_db"], 2.5)
        phase = _levels(np.column_stack((self.x, -self.x)), self.rate)
        self.assertLess(phase["sections"][0]["mono_change_db"], -6)

    def test_whole_mix_hold(self):
        from bounce import digest
        from jobs import _verify_comparison

        root = self.root / "OriginalComparison"
        root.mkdir()
        for n in ("Dry", "A", "B"):
            (root / (n + ".wav")).write_bytes(n.encode())
        check = {
            "source_sha256": digest(root / "Dry.wav"),
            "candidate_sha256": "selected",
            "failures": [],
            "review": ["mono cancellation"],
            "event_count": 1,
            "technical_status": "review",
            "previews": {
                n: {"sha256": digest(root / (n + ".wav")), "lufs": -17} for n in "AB"
            },
        }
        report = {
            "whole_mix": check,
            "selected_sha256": "selected",
            "technical_status": "review",
            "retained": str(root / "Dry.wav"),
        }
        self.assertEqual(_verify_comparison(self.root, report, "pass"), "review")
        report["technical_status"] = "pass"
        with self.assertRaisesRegex(ValueError, "decision"):
            _verify_comparison(self.root, report, "pass")
        report["technical_status"] = check["technical_status"] = "fail"
        check["failures"] = ["new silent channel"]
        self.assertEqual(_verify_comparison(self.root, report, "pass"), "fail")

    def test_alignment(self):
        wavfile.write(
            self.root / "short.wav", self.rate, (self.x[:-1] * 32767).astype("int16")
        )
        with self.assertRaisesRegex(ValueError, "aligned"):
            production_pass("back.wav", vocal="short.wav")
        self.assertFalse(list(self.root.glob("LGMS-Pass-*")))

    @unittest.skipUnless(
        shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg required"
    )
    def test_stereo_replay_last_frame(self):
        from bounce import digest
        from input_copies import snapshot_inputs
        from listening import freeze_policy
        from production import _load, _write, replay_vocal

        backing = self.root / "stereo.wav"
        wavfile.write(
            backing,
            self.rate,
            (np.column_stack((self.x, self.x * 0.4)) * 32767).astype("int16"),
        )
        src = {"source": backing, "vocal": self.root / "voice.wav"}
        hashes = {k: digest(p) for k, p in src.items()}
        snapshot_inputs(self.root, src, hashes)
        stems = {}
        mix, controls = _vocal_mix(
            _load(backing)[1], _load(src["vocal"])[1], self.rate, stems, adaptive=False
        )
        for name, data in {**stems, "VocalMix": mix}.items():
            _write(self.root / (name + ".wav"), self.rate, data)
        report = {
            "preferences": freeze_policy({}, "dry"),
            "input_backups": hashes,
            "vocal": controls,
            "deess": {"bypass_reason": "dry vocal chain", "peak_cut_db": 0},
        }
        result = replay_vocal(self.root, report)
        self.assertEqual(result["channels"], 2)
        self.assertEqual(
            set(result["maximum_sample_error"]),
            {"Backing.wav", "Lead.wav", "VocalMix.wav"},
        )
        mix[-1, 1] += 0.001
        (self.root / "VocalMix.wav").rename(self.root / "saved.wav")
        _write(self.root / "VocalMix.wav", self.rate, mix)
        with self.assertRaisesRegex(ValueError, "VocalMix differs"):
            replay_vocal(self.root, report)

    def test_quiet_ess_delivery(self):
        t = np.arange(len(self.y)) / self.rate
        voice = self.y * 0.2 + 0.02 * np.sin(2 * np.pi * 6600 * t) * (
            (t > 2) & (t < 2.2)
        )
        wavfile.write(
            self.root / "quiet.wav", self.rate, (voice * 32767).astype("int16")
        )
        result = production_pass("back.wav", "ref.wav", "quiet.wav")
        self.assertGreater(result["deess"]["trial_high_reduction_db"], 2)
        self.assertTrue(result["deess"]["applied"])
        self.assertEqual(result["vocal_replay"]["frames"], len(voice))
        from delivery_inventory import verify_delivery
        from production import replay_vocal

        moved = self.root / "moved"
        Path(result["folder"]).rename(moved)
        result["folder"] = str(moved)
        (self.root / "quiet.wav").rename(self.root / "offline.wav")
        self.assertEqual(
            verify_delivery("moved")["vocal_replay"], result["vocal_replay"]
        )
        self.assertIn("Vocal render verification", (moved / "Report.html").read_text())
        report = json.loads((moved / "Production.json").read_text())
        report["deess"]["applied"] = False
        with self.assertRaisesRegex(ValueError, "De-essing evidence"):
            replay_vocal(moved, report)
        report["deess"]["applied"] = True
        report["vocal"]["bus_gain_db"] += 1
        with self.assertRaisesRegex(ValueError, "balance controls"):
            replay_vocal(moved, report)
        report["vocal"]["bus_gain_db"] -= 1
        lead, bed = moved / "Lead.wav", moved / "Backing.wav"
        lead.rename(moved / "swap.wav")
        bed.rename(lead)
        (moved / "swap.wav").rename(bed)
        with self.assertRaisesRegex(ValueError, "Lead differs"):
            replay_vocal(moved, report)
        self.assertIn(
            "De-essing trial", (Path(result["folder"]) / "Report.html").read_text()
        )

    def test_end_to_end(self):
        initial = {p: p.read_bytes() for p in self.root.glob("*.wav")}
        result = production_pass("back.wav", "ref.wav", "voice.wav")
        folder = Path(result["folder"])
        data = json.loads((folder / "Production.json").read_text())
        self.assertEqual(
            set(data["checks"]),
            {
                "Quiet.wav",
                "Mono.wav",
                "SmallSpeaker.wav",
                "VocalMix.wav",
                "Lead.wav",
                "Backing.wav",
            },
        )
        self.assertEqual(
            set(data["delivery"]["files"]),
            {
                p.relative_to(folder).as_posix()
                for p in folder.rglob("*")
                if p.is_file() and p.name != "Production.json"
            },
        )
        self.assertEqual(result["delivery"]["stems"], ["Backing.wav", "Lead.wav"])
        self.assertFalse(data["release_approved"])
        self.assertEqual(data["diagnosis"], result["diagnosis"])
        import re
        from urllib.parse import unquote

        page = Path(result["report"]).read_text()
        self.assertIn("Verified input copies", page)
        for key, basename in (
            ("source", "back"),
            ("reference", "ref"),
            ("vocal", "voice"),
        ):
            backup = folder / "Inputs" / (key + ".wav")
            self.assertEqual(
                backup.read_bytes(), initial[self.root / (basename + ".wav")]
            )
            self.assertIn(key, result["input_backups"])
        self.assertNotIn(str(self.root), page)
        self.assertNotIn("<script", page)
        self.assertEqual(page.count("<audio"), 4)
        self.assertIn("Isolated lead · pitch review", page)
        self.assertEqual(
            result["diagnosis"]["vocal_review"]["basis"], "equal temperament"
        )
        self.assertIn("Vocal space", page)
        self.assertEqual(result["vocal"]["processor"], "selective")
        self.assertIn("Local reference comparison", page)
        self.assertIn("Rechecked on the processed stems", page)
        self.assertEqual(result["outcomes"], data["outcomes"])
        self.assertEqual(result["reference_comparison"], data["reference_comparison"])
        self.assertIn("Matched listening comparison", page)
        for uri in re.findall(r'(?:href|src)="([^"]+)"', page):
            if uri.startswith("#"):
                self.assertIn(f"id='{uri[1:]}'", page)
            else:
                self.assertTrue((folder / unquote(uri)).is_file(), uri)
        self.assertEqual(data["history"][0]["stage"], "analysis")
        self.assertEqual(data["history"][-1]["stage"], "production_manifest")
        self.assertTrue(Path(result["selected"]).is_file())
        dry = wavfile.read(folder / "OriginalComparison" / "Dry.wav")[1] / 2**31
        np.testing.assert_allclose(dry, self.x + self.y, atol=7e-5)
        previews = data["whole_mix"]["previews"]
        self.assertLessEqual(abs(previews["A"]["lufs"] - previews["B"]["lufs"]), 0.2)
        self.assertIn("presence", data["reference_delta_db"])
        lead, bed, mix = [
            wavfile.read(folder / (name + ".wav"))[1].astype(float) / 2147483648
            for name in ("Lead", "Backing", "VocalMix")
        ]
        np.testing.assert_allclose(lead + bed, mix, atol=2e-7)
        self.assertAlmostEqual(data["deess"]["peak_cut_db"], 0, places=3)
        self.assertEqual(initial, {p: p.read_bytes() for p in initial})

    @unittest.skipUnless(
        shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg required"
    )
    def test_worker(self):
        import jobs

        jobs.save_preference("style", "acoustic")
        inputs = {"source": "back.wav", "reference": "ref.wav", "vocal": "voice.wav"}
        job = jobs.enqueue_production(**inputs)["job"]
        self.assertTrue(jobs.enqueue_production(**inputs)["existing"])
        jobs.save_preference("style", "live")
        self.assertTrue(jobs.worker())
        status = jobs.review_status(job)
        self.assertEqual(status["state"], "complete", status)
        self.assertEqual(status["kind"], "production")
        self.assertIn("vocal_balance", [s["stage"] for s in status["history"]])
        self.assertIn("vocal_pitch", [s["stage"] for s in status["history"]])
        self.assertIn("vocal_review", jobs.review_result(job)["diagnosis"])
        self.assertFalse(jobs.review_result(job)["release_approved"])
        root = Path(status["folder"])
        manifest = json.loads((root / "Production.json").read_text())
        self.assertEqual(jobs.review_result(job)["deess"], manifest["deess"])
        from delivery_inventory import verify_delivery

        receipt = jobs.review_result(job)["delivery"]
        self.assertTrue(
            verify_delivery(str(root), receipt["manifest_sha256"])[
                "external_hash_checked"
            ]
        )
        self.assertEqual(manifest["preferences"]["style"], "acoustic")
        self.assertIn("whole_mix", jobs.review_result(job))
        self.assertEqual(jobs.review_result(job)["diagnosis"], manifest["diagnosis"])
        import listening

        with patch("listening.secrets.randbelow", return_value=1):
            trial = listening.vocal_comparison(job)
        self.assertNotIn("mapping", trial)
        self.assertEqual(listening.vocal_preferences("acoustic")["trial_ids"], [])
        result = listening.blind_choice(trial["trial"], "B")
        self.assertEqual(result["vocal_chain"], "dry")
        self.assertEqual(result["processor"], "selective")
        self.assertEqual(
            listening.vocal_preferences("acoustic", "broadband")["trial_ids"], []
        )
        self.assertEqual(listening.vocal_preferences("acoustic")["counts"]["dry"], 1)
        self.assertEqual(listening.vocal_preferences()["counts"]["dry"], 0)
        details = jobs.review_result(job)
        report = Path(details["report"])
        self.assertEqual(details["vocal"]["bands"][0]["event_count"], 1)
        self.assertEqual(details["vocal"]["bands"][1]["peak_cut_db"], 0)
        self.assertEqual(details["history"], manifest["history"])
        self.assertEqual(details["outcomes"], manifest["outcomes"])
        self.assertEqual(details["outcomes"]["alert_count"], 0)
        self.assertEqual(details["playback"]["kind"], "simulation")
        with self.assertRaisesRegex(ValueError, "Timestamp"):
            listening.playback_feedback(job, "headphones", "fixture", second=88)
        with self.assertRaisesRegex(ValueError, "physical"):
            listening.playback_feedback(job, "simulation", "fixture")
        feedback = listening.playback_feedback(
            job, "headphones", "synthetic test only", second=1.5
        )
        self.assertFalse(feedback["blind_vote"])
        self.assertFalse(feedback["release_approved"])
        entry = jobs.review_status(job)["history"][-1]
        self.assertEqual(entry["state"], "playback_feedback")
        self.assertEqual(
            json.loads(entry["detail"])["sha256"], details["playback"]["source_sha256"]
        )
        self.assertEqual(len(listening.listening_history()), 1)
        ref = details["reference_comparison"]
        self.assertEqual(ref["retained_sha256"], details["playback"]["source_sha256"])
        self.assertEqual(ref["reference_sha256"], details["input_backups"]["reference"])
        previews = ref["previews"]
        self.assertLessEqual(abs(previews["A"]["lufs"] - previews["B"]["lufs"]), 0.2)
        path = root / "ReferenceComparison" / "B.wav"
        saved = path.read_bytes()
        path.write_bytes(b"altered")
        with self.assertRaisesRegex(ValueError, "Reference preview"):
            jobs.review_result(job)
        path.write_bytes(saved)
        backup = root / "Inputs" / "vocal.wav"
        self.assertEqual(details["input_backups"], manifest["input_backups"])
        backup.write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "backup changed"):
            jobs.review_result(job)
        backup.write_bytes((self.root / "voice.wav").read_bytes())
        phone = root / "Playback" / "Mobile.wav"
        saved_phone = phone.read_bytes()
        phone.write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "simulation changed"):
            jobs.review_result(job)
        phone.write_bytes(saved_phone)
        saved_page = report.read_bytes()
        report.write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "report changed"):
            jobs.review_result(job)
        report.write_bytes(saved_page)
        preview = root / "OriginalComparison" / "B.wav"
        saved = preview.read_bytes()
        preview.write_bytes(b"edited")
        with self.assertRaisesRegex(ValueError, "Whole mix"):
            jobs.review_result(job)
        preview.write_bytes(saved)
        (root / "Mono.wav").write_bytes(b"edited")
        with self.assertRaisesRegex(ValueError, "Playback"):
            jobs.review_result(job)
        with jobs.database() as db:
            jobs.mark(db, job, "running", "production_manifest")
        self.assertFalse(jobs.worker())
        self.assertEqual(jobs.review_status(job)["state"], "interrupted")

    @unittest.skipUnless(shutil.which("ffprobe"), "FFprobe required")
    def test_changed_vocal(self):
        import jobs

        job = jobs.enqueue_production("back.wav", vocal="voice.wav")["job"]
        (self.root / "voice.wav").write_bytes(b"edited")
        self.assertTrue(jobs.worker())
        self.assertEqual(jobs.review_status(job)["state"], "failed")
        self.assertFalse(list(self.root.glob("LGMS-Pass-*")))

    @unittest.skipUnless(
        shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg required"
    )
    def test_retained_dry_session(self):
        from delivery_inventory import verify_delivery
        from stem_session import verify_stem_session

        # Force the decision only. The actual audio, delivery and replay run locally.
        with patch(
            "production.compare_sections",
            return_value=[{"second": 1, "issue": "synthetic hold"}],
        ):
            result = production_pass("back.wav", "ref.wav", "voice.wav")
        root = Path(result["folder"]).rename(self.root / "Copied")
        receipt = verify_delivery(str(root), result["delivery"]["manifest_sha256"])
        self.assertEqual(receipt["premaster"], "OriginalComparison/Dry.wav")
        self.assertEqual(receipt["premaster"], receipt["retained"])
        self.assertEqual(receipt["trial_premaster"], "Review/Premaster.wav")
        self.assertEqual(receipt["stem_session"], receipt["dry_stem_session"])
        verify_stem_session(
            str(root / receipt["stem_session"]), receipt["stem_session_sha256"]
        )
        self.assertLessEqual(receipt["dry_maximum_sample_error"], 4e-7)
        for file, src in zip(receipt["stems"], ["back.wav", "voice.wav"], strict=True):
            self.assertEqual((root / file).read_bytes(), (self.root / src).read_bytes())
        (root / receipt["stems"][0]).write_bytes(b"broken")
        with self.assertRaisesRegex(ValueError, "checksum"):
            verify_delivery(str(root))

    def test_dry_balance(self):
        import jobs
        import listening

        backing = np.column_stack((self.x, self.x))
        out, changes = _vocal_mix(backing, self.y[:, None], self.rate, adaptive=False)
        np.testing.assert_allclose(out, backing + self.y[:, None], atol=1e-7)
        self.assertEqual(changes["maximum_backing_reduction_db"], 0)
        jobs.save_preference("vocal_chain", "learn")
        self.assertEqual(
            listening.freeze_policy(jobs.studio_preferences(), "dry")["vocal_policy"][
                "mode"
            ],
            "dry",
        )
        with self.assertRaises(ValueError):
            jobs.save_preference("vocal_chain", "any")
        with self.assertRaises(ValueError):
            production_pass("back.wav", vocal_chain="dry")

    @unittest.skipUnless(
        shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg required"
    )
    def test_learnt_queue(self):
        import jobs
        import listening

        jobs.save_preference("vocal_chain", "learn")
        pattern = {
            "style": "",
            "recommendation": "dry",
            "counts": {"dry": 3},
            "trial_ids": ["1", "2", "3"],
        }
        with patch("listening.vocal_preferences", return_value=pattern):
            job = jobs.enqueue_production("back.wav", vocal="voice.wav")["job"]
        jobs.save_preference("vocal_chain", "adaptive")
        self.assertTrue(jobs.worker())
        status = jobs.review_status(job)
        self.assertEqual(status["state"], "complete", status)
        report = json.loads((Path(status["folder"]) / "Production.json").read_text())
        self.assertEqual(report["preferences"]["vocal_policy"]["mode"], "dry")
        self.assertEqual(
            jobs.review_result(job)["vocal_policy"]["trial_ids"], pattern["trial_ids"]
        )
        self.assertEqual(report["vocal"]["maximum_backing_reduction_db"], 0)
        self.assertEqual(report["deess"]["bypass_reason"], "dry vocal chain")
        with self.assertRaisesRegex(ValueError, "adaptive"):
            listening.vocal_comparison(job)
