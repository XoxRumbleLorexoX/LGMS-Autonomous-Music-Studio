import unittest

from timing_review import analyse_timing


def take(offsets, phase=0, channel=0):
    return [{"channel": channel, "tick": i * 960 + phase + d}
            for i, d in enumerate(offsets)]


def review(notes, grid="sixteenth", **changes):
    data = {"tempo": 120, "length": 32 * 960, "notes": notes, **changes}
    return analyse_timing(data, grid)


class Timing(unittest.TestCase):
    def test_feel_and_outliers(self):
        notes = take([40] * 12 + [100, -70], 480)
        report = review(notes + take([80] * 14, 480, 2) + take([0] * 14))
        self.assertEqual(report["compared_onsets"], 42)
        self.assertEqual(report["flagged"], 2)
        first, second = report["findings"]
        self.assertEqual(first["region_s"], round((13 * 960 + 410) / 1920, 4))
        self.assertEqual(first["difference_ms"], -57.29)
        self.assertEqual(first["severity"], "high")
        self.assertEqual(first["confidence"], "high")
        self.assertEqual(second["channel"], 1)
        self.assertEqual(second["difference_ms"], 31.25)

    def test_swing(self):
        notes = take([0] * 8, 640)
        self.assertEqual(review(notes, "triplet")["flagged"], 0)
        self.assertEqual(review(notes, "triplet")["compared_onsets"], 8)
        self.assertEqual(review(notes)["flagged"], 0)

    def test_sparse_chords_rolls_and_limits(self):
        notes = take([0] * 6)
        self.assertEqual(review(notes * 3)["compared_onsets"], 6)
        result = review(notes + take([20]))
        self.assertEqual(result["ambiguous_slots"], 1)
        self.assertEqual(result["compared_onsets"], 0)
        self.assertIn("insufficient", result["status"])
        many = sum((take([0] * 20 + [60] * 10, phase)
                    for phase in (0, 240, 480)), [])
        self.assertEqual(review(many)["flagged"], 30)
        self.assertEqual(len(review(many)["findings"]), 20)

    def test_reject(self):
        for options in (dict(grid="bad"), dict(tempo_changes=True),
                        dict(tempo=0), dict(length=0)):
            with self.assertRaises(ValueError):
                review(take([0]), **options)
