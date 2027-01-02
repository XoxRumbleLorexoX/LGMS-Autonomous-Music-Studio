import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import startup
import update_notice as notice


class Notice(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(
            patch.dict(os.environ, HOME=str(root), LGMS_AUDIO_ROOT=str(root))
        )
        self.rev = "a" * 40

    def enable(self):
        startup.install(notice.plan(), notice.LABEL, notice.SCRIPT)

    def test_separate(self):
        with patch.object(notice, "remote_revision", return_value=self.rev) as probe:
            self.assertEqual(notice.status(None)["state"], "disabled")
            with self.assertRaises(ValueError):
                notice.login()
            self.enable()
            self.enable()
            self.assertIsNone(startup.read_config())
            self.assertEqual(notice.status(None)["state"], "pending")
            probe.assert_not_called()
            with patch("startup.shutil.which", side_effect=lambda n: "/bin/" + n):
                startup.enable()
            notice.login()
            self.assertEqual(notice.status(self.rev)["state"], "same")
            self.assertEqual(notice.status(None)["state"], "unknown")
            self.assertEqual(notice.status("b" * 40)["state"], "different")
            self.assertEqual(notice.cache().stat().st_mode & 0o777, 0o600)
            with patch("time.time", return_value=9999999999):
                self.assertEqual(notice.status(self.rev)["state"], "stale")
            startup.disable(notice.LABEL, notice.SCRIPT)
            self.assertIsNotNone(startup.read_config())
            with self.assertRaises(ValueError):
                notice.login()
            probe.assert_called_once()

    def test_timeout_and_tampering(self):
        self.enable()
        with patch.object(
            notice, "remote_revision", side_effect=subprocess.TimeoutExpired("git", 20)
        ):
            notice.login()
        self.assertEqual(notice.status(self.rev)["state"], "unavailable")
        path = notice.cache()
        for bad in [
            "{",
            "null",
            json.dumps({"checked": 1, "revision": "sensitive path"}),
        ]:
            path.write_text(bad)
            self.assertEqual(notice.status(self.rev), {"state": "invalid"})
        path.rename(path.with_suffix(".old"))
        path.symlink_to(path.with_suffix(".old"))
        self.assertEqual(notice.status(None)["state"], "invalid")

    def test_public_ref_only(self):
        with patch("subprocess.run") as run:
            run.return_value.stdout = self.rev + "\t" + notice.REF + "\n"
            self.assertEqual(notice.remote_revision(), self.rev)
            call = run.call_args
            self.assertEqual(call.args[0][-2:], [notice.REMOTE, notice.REF])
            self.assertEqual(call.kwargs["timeout"], 20)
            self.assertNotIn("LGMS_AUDIO_ROOT", call.kwargs["env"])
            self.assertEqual(call.kwargs["env"]["GIT_TERMINAL_PROMPT"], "0")
            run.return_value.stdout = self.rev + "\trefs/heads/main"
            with self.assertRaises(ValueError):
                notice.remote_revision()
