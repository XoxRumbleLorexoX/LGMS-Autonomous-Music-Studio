import json
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import acceptance


class Ledger(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        env = patch.dict(os.environ, HOME=str(self.root), LGMS_AUDIO_ROOT=str(self.root))
        env.start()
        self.addCleanup(env.stop)

    def test_empty_and_refusal(self):
        status = acceptance.acceptance_status()
        self.assertEqual(status["missing"], 100)
        self.assertFalse(status["numeric_targets_met"])
        with (
            patch("acceptance.platform.system", return_value="Linux"),
            self.assertRaises(ValueError),
        ):
            acceptance.record("example", "job", "trial", "test", 0, "fixture")

    def test_ledger_with_simulated_evidence(self):
        # The temporary database is never mixed with a real listener cohort.
        with (
            patch("acceptance.platform.system", return_value="Darwin"),
            patch("acceptance.proof") as proof,
        ):
            proof.return_value = (
                "file",
                "copy",
                "output",
                "trial",
                "hash",
                "second",
                "edited",
                {"decoded": ["baseline", "candidate"], "ballot": "fixture"},
            )
            acceptance.record("copy", "job", "trial", "listener", 0, "simulated")
            with self.assertRaises(sqlite3.IntegrityError):
                acceptance.record("copy", "job", "trial", "listener", 0, "simulated")
            status = acceptance.acceptance_status()
            self.assertEqual(status["candidate_preferences"], 1)
            self.assertEqual(status["missing"], 99)
            self.assertFalse(status["numeric_targets_met"])
            proof.side_effect = ValueError("modified")
            status = acceptance.acceptance_status()
            self.assertEqual(status["unverified"], 1)
            self.assertEqual(status["candidate_preferences"], 0)

    def test_synthetic_threshold_and_revalidation(self):
        # Temporary database with dummy identifiers only. No audio or listener claims.
        def simulated(working, job, trial):
            index = int(job)
            return (
                f"source-{job}",
                working,
                f"output-{job}",
                trial,
                f"hash-{job}",
                "second" if index < 90 else "tie",
                "edit",
                {"decoded": [f"before-{job}", f"after-{job}"], "ballot": trial},
            )

        with (
            patch("acceptance.platform.system", return_value="Darwin"),
            patch("acceptance.proof", side_effect=simulated) as proof,
        ):
            for i in range(100):
                acceptance.record(
                    f"work-{i}", str(i), f"trial-{i}", f"listener-{i}", 0, "fixture"
                )
            status = acceptance.acceptance_status()
            self.assertTrue(status["numeric_targets_met"])
            self.assertEqual(status["ties"], 10)
            self.assertFalse(status["release_approved"])
            with self.assertRaisesRegex(ValueError, "full"):
                acceptance.record("extra", "100", "extra", "extra", 0, "fixture")
            with acceptance.database() as db:
                db.execute("UPDATE acceptance SET prompts=1 WHERE trial='trial-94'")
            status = acceptance.acceptance_status()
            self.assertFalse(status["numeric_targets_met"])
            self.assertEqual(status["prompted_sessions"], 1)

            def broken(work, job, trial):
                if job == "0":
                    raise RuntimeError("Unavailable audio decoder")
                return simulated(work, job, trial)

            proof.side_effect = broken
            status = acceptance.acceptance_status()
            self.assertEqual(status["valid_sessions_needed"], 1)
            self.assertEqual(status["candidate_preferences_needed"], 1)
            self.assertEqual(status["missing"], 0)
            self.assertEqual(status["unverified"], 1)
            self.assertFalse(status["numeric_targets_met"])

    def test_audio_reuse_and_changed_ballot(self):
        def simulated(work, job, trial):
            return (
                job,
                work,
                job,
                trial,
                job,
                "second",
                "edited",
                {"decoded": [job + "-base", job + "-candidate"], "ballot": trial},
            )

        with (
            patch("acceptance.platform.system", return_value="Darwin"),
            patch("acceptance.proof") as proof,
        ):
            proof.side_effect = simulated
            acceptance.record("w1", "one", "t1", "l1", 0, "fixture")
            other = simulated("w2", "two", "t2")
            other[-1]["decoded"][0] = "one-candidate"
            proof.side_effect = None
            proof.return_value = other
            with self.assertRaisesRegex(sqlite3.IntegrityError, "Decoded audio"):
                acceptance.record("w2", "two", "t2", "l2", 0, "fixture")
            changed = simulated("w1", "one", "t1")
            changed[-1]["ballot"] = "changed"
            proof.return_value = changed
            self.assertEqual(acceptance.acceptance_status()["candidate_preferences"], 0)
            self.assertEqual(
                acceptance.acceptance_status()["unverified_by_stage"],
                {"changed_ballot_or_audio": 1},
            )
            # An older registration has no stored PCM fingerprints. Recheck
            # both entries at read time regardless of the anonymous label.
            with acceptance.database() as db:
                db.execute(
                    "UPDATE acceptance SET notes=?",
                    (
                        json.dumps(
                            {"job": "one", "edited": "edited", "device": "fixture"}
                        ),
                    ),
                )
            proof.side_effect = simulated
            self.assertEqual(
                acceptance.acceptance_status()["legacy_unpinned_sessions"], 1
            )
            proof.side_effect = lambda w, j, t: (
                other if j == "two" else simulated(w, j, t)
            )
            acceptance.record("w2", "two", "t2", "l2", 0, "fixture")
            status = acceptance.acceptance_status()
            self.assertEqual(status["repeated_audio_sessions"], 2)
            self.assertEqual(status["unverified_by_stage"], {"repeated_audio": 2})
            self.assertEqual(status["unverified"], 2)
            self.assertEqual(status["valid_sessions"], 0)
            self.assertEqual(status["registered"], 2)

    def test_preflight_excludes_repeated_material(self):
        work = self.root / "Edit.band"
        first = self.root / "Baseline.wav"
        first.write_bytes(b"baseline")
        selected = self.root / "job" / "Review" / "Candidate.wav"
        selected.parent.mkdir(parents=True)
        selected.write_bytes(b"result")
        report = {
            "selected": str(selected),
            "selected_sha256": acceptance.digest(selected),
            "mixer": {"working_sha256": "edit"},
            "whole_mix": {"source_sha256": acceptance.digest(first)},
        }
        session = (
            work,
            {"source": "file", "sha256": "fixture"},
            {"id": "job"},
            report,
            selected,
            b"fixture",
        )
        levels = {"A": {"lufs": -14.1}, "B": {"lufs": -14}}
        with (
            patch("acceptance._session", return_value=session),
            patch("acceptance._recheck"),
            patch("acceptance.fingerprint", return_value="edit"),
            patch("acceptance._pair_specs", return_value=(self.root, [])),
            patch(
                "acceptance._render_pair", return_value=([], levels, ["same", "other"])
            ),
        ):
            ready = acceptance.acceptance_preflight(str(work), "job")
            self.assertEqual(ready["comparison_tool"], "mixer_comparison")
            self.assertEqual(ready["cohort_blockers"], [])
            with acceptance.database() as db:
                db.execute(
                    "INSERT INTO acceptance VALUES(?,?,?,?,?,?,?,?,?,?)",
                    (
                        "file",
                        "session",
                        "output",
                        "t",
                        "hash",
                        "code",
                        0,
                        0,
                        "tie",
                        json.dumps({"evidence": {"decoded": ["same", "different"]}}),
                    ),
                )
            blocked = acceptance.acceptance_preflight(str(work), "job")
            self.assertEqual(
                blocked["cohort_blockers"],
                ["project_already_registered", "audio_already_registered"],
            )
            self.assertIsNone(blocked["comparison_tool"])
            levels["B"]["lufs"] = -10
            with self.assertRaisesRegex(ValueError, "level matching"):
                acceptance.acceptance_preflight(str(work), "job")

    def test_listener_codes(self):
        def fixture(work, job, trial):
            return (
                "src" + job,
                work,
                "out" + job,
                trial,
                "hash" + job,
                "second",
                "edited",
                {"decoded": [job + "-A", job + "-B"], "ballot": trial},
            )

        with (
            patch("acceptance.platform.system", return_value="Darwin"),
            patch("acceptance.proof", side_effect=fixture),
        ):
            acceptance.record("w1", "1", "t1", "  Panel  １２ ", 0, "fixture")
            with self.assertRaisesRegex(sqlite3.IntegrityError, "Listener code"):
                acceptance.record("w2", "2", "t2", "PANEL\u200b 12", 0, "fixture")
            with self.assertRaises(ValueError):
                acceptance.record("w2", "2", "t2", "\u200b", 0, "fixture")
            acceptance.record("w2", "2", "t2", "panel 13", 0, "fixture")
            self.assertEqual(acceptance.acceptance_status()["valid_sessions"], 2)
            with acceptance.database() as db:
                db.execute(
                    "UPDATE acceptance SET listener='panel  １２' WHERE trial='t2'"
                )
            status = acceptance.acceptance_status()
            self.assertEqual(status["repeated_listener_sessions"], 2)
            self.assertEqual(
                status["unverified_by_stage"], {"repeated_listener_code": 2}
            )
            self.assertEqual(status["candidate_preferences"], 0)
            self.assertEqual(status["valid_sessions"], 0)
            self.assertNotIn("panel", json.dumps(status))

    def test_changed_during_preflight(self):
        from projects import snapshot

        package = self.root / "Fixture.band"
        package.mkdir()
        (package / "Data").write_text("initial")
        work = Path(snapshot(str(package))["working"])
        (work / "Data").write_text("saved edit")
        record = json.loads((work.parent / "snapshot.json").read_text())
        edited = acceptance.fingerprint(work)
        row = {
            "sha": "pass:fixture",
            "source": str(work.parent / "Edited.wav"),
            "attempts": 1,
            "id": "test",
        }
        output = acceptance.folder(row)
        output.mkdir()
        manifest = output / "Production.json"
        manifest.write_bytes(b"{}")
        with patch("acceptance.inspect_actions"):
            acceptance._recheck(work, record, row, b"{}", edited)
            manifest.write_bytes(b"{ }")
            with self.assertRaisesRegex(ValueError, "Session changed"):
                acceptance._recheck(work, record, row, b"{}", edited)
            manifest.write_bytes(b"{}")
            (work / "Data").write_text("new edit")
            with self.assertRaisesRegex(ValueError, "Session changed"):
                acceptance._recheck(work, record, row, b"{}", edited)

    def test_order(self):
        work = self.root / "Edit.band"
        log = work.parent / "actions.jsonl"

        def entry(tool):
            return "".join(
                json.dumps([0, "visualfart", "gb_" + tool, state]) + "\n"
                for state in ("started", "returned")
            )

        log.write_text(entry("open_project") + entry("export_song"))
        with self.assertRaises(ValueError):
            acceptance.inspect_actions(work)
        log.write_text(
            "".join(
                map(
                    entry,
                    (
                        "open_project",
                        "save_project",
                        "close_project",
                        "open_project",
                        "export_song",
                    ),
                )
            )
        )
        acceptance.inspect_actions(work)
        with log.open("a") as f:
            f.write(json.dumps([0, "visualfart", "gb_save_project", "started"]))
        with self.assertRaises(ValueError):
            acceptance.inspect_actions(work)
