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
        self.root = Path(tmp.name)
        env = patch.dict(os.environ, HOME=tmp.name, LGMS_AUDIO_ROOT=tmp.name)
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
