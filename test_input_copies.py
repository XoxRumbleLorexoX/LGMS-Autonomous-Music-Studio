import os
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

import jobs
from bounce import digest
from input_copies import restore_inputs, snapshot_inputs, verify_inputs


class Copies(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(
            patch.dict(os.environ, HOME=str(self.root), LGMS_AUDIO_ROOT=str(self.root))
        )
        self.sources = {}
        for index, key in enumerate(("source", "vocal", "reference")):
            path = self.root / f"take{index}.wav"
            with wave.open(str(path), "wb") as w:
                w.setparams((1, 2, 24000, 0, "NONE", "not compressed"))
                w.writeframes(bytes([index, 0]) * 24000)
            self.sources[key] = path
        self.hashes = {k: digest(p) for k, p in self.sources.items()}
        with patch.object(
            jobs,
            "inspect_audio",
            return_value={
                "format": "wav",
                "rate": 24000,
                "frames": 24000,
                "channels": 1,
            },
        ):
            self.job = jobs.enqueue_production(
                **{k: str(p) for k, p in self.sources.items()}
            )["job"]
        with jobs.database() as db:
            self.folder = jobs.folder(jobs.get(db, self.job))
        self.folder.mkdir()
        self.copies = snapshot_inputs(self.folder, self.sources, self.hashes)

    def test_restore_after_move(self):
        self.sources["vocal"].rename(self.root / "moved.wav")
        self.sources["source"].write_bytes(b"new take")
        first = restore_inputs(self.job)
        second = restore_inputs(self.job)
        self.assertNotEqual(first["files"], second["files"])
        self.assertEqual(self.sources["source"].read_bytes(), b"new take")
        self.assertFalse(self.sources["vocal"].exists())
        for key, path in first["files"].items():
            self.assertEqual(digest(Path(path)), self.hashes[key])
            self.assertFalse(Path(path).samefile(self.copies[key]))

    def test_substitution(self):
        self.copies["vocal"].write_bytes(b"other take")
        with self.assertRaisesRegex(ValueError, "backup changed"):
            restore_inputs(self.job)
        self.assertFalse(list(self.root.glob("LGMS-Restored-*")))

    def test_reject_links(self):
        path = self.copies["source"]
        path.rename(self.root / "moved.wav")
        path.symlink_to(self.sources["source"])
        with self.assertRaisesRegex(ValueError, "backup changed"):
            restore_inputs(self.job)
        path.rename(self.root / "link.wav")
        os.link(self.sources["source"], path)
        with self.assertRaisesRegex(ValueError, "backup changed"):
            verify_inputs(path.parent, {"source": self.hashes["source"]})

    def test_archive_needs_completed_pin(self):
        from delivery_inventory import verify_delivery

        with self.assertRaisesRegex(ValueError, "completed production"):
            restore_inputs(self.job, str(self.folder))
        with jobs.database() as db:
            jobs.mark(db, self.job, "complete", "fixture")
        with self.assertRaisesRegex(ValueError, "Missing recorded"):
            verify_delivery(job=self.job)
        with jobs.database() as db:
            db.execute("DELETE FROM output_hashes WHERE job=?", (self.job,))
        with self.assertRaisesRegex(ValueError, "No saved worker hash"):
            restore_inputs(self.job, str(self.folder), True)
        self.assertFalse(list(self.root.glob("LGMS-Restored-*")))

    def test_space(self):
        with (
            patch("input_copies.shutil.disk_usage") as usage,
            self.assertRaisesRegex(ValueError, "Insufficient space"),
        ):
            usage.return_value.free = 0
            restore_inputs(self.job)
        self.assertFalse(list(self.root.glob("LGMS-Restored-*")))

    def test_exclusive(self):
        with self.assertRaises(FileExistsError):
            snapshot_inputs(self.folder, self.sources, self.hashes)
        self.assertEqual(
            verify_inputs(self.folder / "Inputs", self.hashes), self.copies
        )
