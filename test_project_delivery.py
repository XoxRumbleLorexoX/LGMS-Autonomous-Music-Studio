import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from project_delivery import save_projects, verify_projects
from projects import session_identity, snapshot


class ProjectArchive(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(
            patch.dict(os.environ, HOME=str(root), LGMS_AUDIO_ROOT=str(root))
        )
        self.source = root / "Fixture.band"
        (self.source / "Media").mkdir(parents=True)
        (self.source / "Media" / "Take").write_bytes(b"synthetic")
        self.work = Path(snapshot(str(self.source))["working"])
        (self.work / "Data").write_bytes(b"changes")
        self.identity = session_identity(self.work)
        self.folder = self.work.parent / "pass"
        self.folder.mkdir()
        self.report = {
            "project_identity": self.identity,
            "mixer": self.identity,
            "input_backups": {"source": "x", "baseline": "y"},
        }

    def save(self):
        save_projects(self.folder, self.identity, lambda stage: None)

    def verify(self):
        return verify_projects(self.folder, self.report, "Review/Candidate.wav")

    def test_retained_edit_and_counts(self):
        self.save()
        result = self.verify()
        self.assertEqual(result["retained"], "Edit.band")
        self.assertEqual(result["packages"]["Edit.band"]["files"], 2)
        self.assertEqual(result["packages"]["Backup.band"]["bytes"], 9)
        self.assertFalse(result["mastering_embedded"])
        with self.assertRaises(FileExistsError):
            self.save()
        self.assertEqual(result, self.verify())

    def test_linked_copy(self):
        self.save()
        os.link(
            self.folder / "GarageBand" / "Edit.band" / "Data", self.folder / "alias"
        )
        with self.assertRaisesRegex(ValueError, "Unsupported"):
            self.verify()

    def test_extra_project(self):
        self.save()
        (self.folder / "GarageBand" / "Other.band").mkdir()
        with self.assertRaisesRegex(ValueError, "layout"):
            self.verify()

    def test_disk_space(self):
        with patch("project_delivery.shutil.disk_usage") as disk:
            disk.return_value.free = 10
            with self.assertRaisesRegex(ValueError, "space"):
                self.save()
        self.assertFalse((self.folder / "GarageBand").exists())

    def test_modified_between_copies(self):
        def change(stage):
            if stage == "archive_edit":
                (self.work / "Data").write_bytes(b"different")

        with self.assertRaisesRegex(ValueError, "differs"):
            save_projects(self.folder, self.identity, change)
        self.assertEqual((self.source / "Media" / "Take").read_bytes(), b"synthetic")
