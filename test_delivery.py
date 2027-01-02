import tempfile
import unittest
from pathlib import Path

from bounce import digest
from delivery import write_report


class Delivery(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        review = self.root / "Review"
        dry = self.root / "OriginalComparison"
        review.mkdir()
        dry.mkdir()
        for folder, name in [
            (review, "Candidate"),
            (dry, "A"),
            (dry, "B"),
            (dry, "Dry"),
        ]:
            (folder / (name + ".wav")).write_bytes(name.encode())
        selected = review / "Candidate.wav"
        levels = {"lufs": -16.0, "lra": 3.1, "dbtp": -1.1}
        self.stats = {
            "selected_file": selected.name,
            "selected_sha256": digest(selected),
            "target_lufs": -16,
            "ceiling_dbtp": -1,
            "source": levels,
            "candidate": levels,
            "trials": [{"method": "gain", "promote": True, "reasons": []}],
        }
        self.report = {
            "selected": str(selected),
            "retained": str(dry / "Dry.wav"),
            "technical_status": "review",
            "review": {"folder": str(review)},
            "vocal": {"maximum_backing_reduction_db": 1, "bus_gain_db": -1},
            "deess": {"applied_peak_cut_db": 0},
            "diagnosis": {"findings": [], "event_count": 0},
            "history": [{"at": "2026-01-01", "stage": "production_manifest"}],
            "whole_mix": {
                "source": levels,
                "source_sha256": digest(dry / "Dry.wav"),
                "failures": [],
                "review": ["<script>bad()</script>"],
                "previews": {
                    k: {"sha256": digest(dry / (k + ".wav")), "lufs": -16}
                    for k in ("A", "B")
                },
            },
        }

    def test_hold(self):
        sha = write_report(self.root, self.report, self.stats)
        path = self.root / "Report.html"
        self.assertEqual(digest(path), sha)
        html = path.read_text()
        self.assertIn('href="OriginalComparison/Dry.wav"', html.split("</header>")[0])
        self.assertNotIn("<script>", html)
        self.assertIn("original stem balance is retained", html)
        with self.assertRaises(FileExistsError):
            write_report(self.root, self.report, self.stats)

    def test_precise_findings(self):
        event = {
            "second": 0.99,
            "end_second": 1.01,
            "channel": 2,
            "issue": "brief channel dropout",
            "delta_db": -85.1,
        }
        self.report["whole_mix"].update(events=[event], event_count=1)
        self.stats["trials"][0]["events"] = [event]
        write_report(self.root, self.report, self.stats)
        page = (self.root / "Report.html").read_text()
        self.assertEqual(
            page.count("0.990–1.010 s · channel 2 · brief channel dropout · -85.10 dB"),
            2,
        )

    def test_preference_fallback(self):
        self.report["preferences"] = {
            "vocal_policy": {
                "mode": "adaptive",
                "requested": "learn",
                "recommendation": None,
                "trial_ids": ["private1", "private2"],
                "repeated": 3,
                "unverified": 1,
                "legacy_unpinned": 1,
            }
        }
        write_report(self.root, self.report, self.stats)
        page = (self.root / "Report.html").read_text()
        self.assertIn("Default used", page)
        self.assertIn("Comparisons counted at submission · 2", page)
        self.assertIn("1 unverified and 3 repeated", page)
        self.assertNotIn("private1", page)

    def test_unmatched(self):
        self.report["whole_mix"]["previews"]["B"]["lufs"] = -15
        with self.assertRaisesRegex(ValueError, "Unmatched"):
            write_report(self.root, self.report, self.stats)

    def test_changed_fallback(self):
        Path(self.report["retained"]).write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "fallback"):
            write_report(self.root, self.report, self.stats)
