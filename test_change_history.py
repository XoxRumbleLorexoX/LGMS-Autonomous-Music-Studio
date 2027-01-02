"""Portable history compatibility and decision integrity on synthetic records."""

import hashlib
import json
import tempfile
import unittest
from pathlib import Path

import change_history as log
from delivery import _run_details


class History(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.report = {
            "history": [
                {"at": "2026-01-01T00:00:00+00:00", "stage": "production_manifest"}
            ],
            "input_backups": {"source": "original"},
            "retained": "Review/Premaster.wav",
            "technical_status": "review",
            "playback": {"source_sha256": "base"},
        }
        self.review = {
            "source_sha256": "base",
            "candidate_sha256": "test",
            "previews": {"A": {"lufs": -20.1}, "B": {"lufs": -20.0}},
            "target_lufs": -16,
            "ceiling_dbtp": -1,
            "failures": [],
            "review": ["<changed>"],
            "trials": [
                {
                    "method": "gain",
                    "promote": False,
                    "reasons": ["<changed>"],
                    "sha256": "test",
                }
            ],
            "stop_reason": "signal changes require listening",
        }

    def test_old_log_new_revision(self):
        legacy, info = log._payload(self.root, self.report, self.review, 1)
        self.assertNotIn("version", info)
        self.report["change_history"] = info
        log.verify(self.root, self.report, self.review)
        self.assertTrue(log.summary(json.loads(legacy))["legacy"])
        previous = self.root / log.PRIOR
        previous.parent.mkdir()
        previous.write_bytes(legacy)
        self.report["preferences"] = {
            "stem_revision": {
                "parent_sha256": "base",
                "parent_history_sha256": info["sha256"],
                "edits": [{"track": 1, "mute": True}],
            }
        }
        self.report["retained"] = "Revision/Parent.wav"
        comparison = {
            **self.review,
            "event_count": 1,
            "events": [{"issue": "level shift", "second": 1}],
        }
        self.report["revision_check"] = {
            "keep_parent": True,
            "reasons": ["Review"],
            "comparison": comparison,
            "chain_comparison": comparison,
        }
        self.report["change_history"] = log.write(self.root, self.report, self.review)
        log.verify(self.root, self.report, self.review)
        raw = (self.root / log.NAME).read_bytes()
        self.assertTrue(raw.startswith(legacy))
        log._validate_chain(raw, "base")
        row = json.loads(raw.splitlines()[-1])
        run = log.summary(row)
        self.assertEqual(run["comparisons"][1]["preview_b"], "retained mix")
        self.assertEqual(run["decision"], "Previous mix restored")
        self.assertIn("&lt;changed&gt;", _run_details(run))
        self.assertNotIn("<changed>", _run_details(run))
        self.review["target_lufs"] = -19
        with self.assertRaisesRegex(ValueError, "recorded decisions"):
            log.verify(self.root, self.report, self.review)
        previous.write_bytes(legacy + b" ")
        with self.assertRaisesRegex(ValueError, "Previous production history"):
            log.verify(self.root, self.report, self.review)

    def test_invalid_retained_version(self):
        initial, _ = log._payload(self.root, self.report, self.review, 2)
        row = {
            "version": 2,
            "parent_sha256": "base",
            "parent_history_sha256": hashlib.sha256(initial).hexdigest(),
            "proposed_sha256": "new",
            "retained_sha256": "other",
            "release_approved": False,
        }
        good = (
            initial
            + json.dumps(dict(row, held=False, retained_sha256="new")).encode()
            + b"\n"
        )
        self.assertEqual(log._validate_chain(good, "new")["kept_revisions"], 1)
        for held in (True, False):
            with (
                self.subTest(held=held),
                self.assertRaisesRegex(ValueError, "revision"),
            ):
                log._validate_chain(
                    initial + json.dumps(dict(row, held=held)).encode() + b"\n", "other"
                )

    def test_bounds(self):
        for args in [{"limit": 0}, {"limit": 26}, {"offset": -1}, {"limit": True}]:
            with self.subTest(**args), self.assertRaisesRegex(ValueError, "limit"):
                log.production_history(**args)
