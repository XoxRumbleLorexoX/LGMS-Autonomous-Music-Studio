import fcntl
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import jobs
import studio


class Health(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = str(Path(tmp.name).resolve())
        self.enterContext(
            patch.dict(os.environ, HOME=home, LGMS_AUDIO_ROOT=home)
        )

    async def test_combined(self):
        catalogue = {
            "groups": {
                "check": [
                    {"route": "visualfart:gb_check_permissions", "allowed": True},
                    {"route": "visualfart:gb_save_project", "allowed": False},
                ]
            },
            "errors": {},
        }
        probe = {
            "content": [
                {
                    "text": "Accessibility permission: granted\nGarageBand: installed\nGarageBand: not running"
                }
            ]
        }
        with (
            patch.object(
                studio, "studio_catalogue", return_value=catalogue
            ) as discover,
            patch.object(studio, "invoke_tool", return_value=probe) as invoke,
            patch.object(studio, "STARTUP_REVISION", "a" * 40),
            patch.object(studio, "checkout_revision", return_value="b" * 40),
        ):
            report = await studio.studio_health(True, True)
        self.assertEqual(report["update_check"], {"state": "disabled"})
        self.assertTrue(report["restart_required"])
        self.assertEqual(report["checkout_revision"], "b" * 40)
        self.assertEqual(report["startup_revision"], "a" * 40)
        discover.assert_awaited_once()
        invoke.assert_awaited_once_with("visualfart", "gb_check_permissions", {})
        self.assertFalse(report["garageband_running"])
        self.assertEqual(report["routes"]["visualfart:gb_save_project"], "disabled")
        self.assertIn("diagnose_audio", report["studio_tools"])
        self.assertEqual(len(report["studio_tools"]), report["studio_tool_count"])
        self.assertEqual(report["worker"]["database"], "absent")
        self.assertFalse(jobs.state_dir(create=False).exists())

    async def test_failure_isolation(self):
        path = jobs.state_dir() / "reviews.sqlite"
        path.write_bytes(b"PRIVATE")
        with patch.object(
            studio, "studio_catalogue", side_effect=ValueError("PRIVATE")
        ):
            report = await studio.studio_health(True)
        self.assertEqual(report["worker"]["database"], "unavailable")
        self.assertIsNone(report["worker"]["emergency_stop"])
        self.assertEqual(report["provider_errors"], {"configuration": "ValueError"})
        self.assertNotIn("PRIVATE", json.dumps(report))
        self.assertEqual(path.read_bytes(), b"PRIVATE")

    def test_worker_snapshot(self):
        with jobs.database() as db:
            for i in range(33):
                db.execute(
                    "INSERT INTO jobs(id,state,source) VALUES(?,?,?)",
                    (str(i), "queued", "PRIVATE"),
                )
            db.execute("INSERT INTO jobs(id,state) VALUES('bad','PRIVATE')")
            jobs._heartbeat(db)
        with (jobs.state_dir() / "worker.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            status = jobs.queue_health()
            self.assertEqual(status["counts"], {"queued": 33, "unknown": 1})
            self.assertTrue(status["worker_locked"])
            self.assertNotIn("PRIVATE", json.dumps(status))
            self.assertEqual(status["heartbeat"], "recent")
            with patch("jobs.time.time", return_value=time.time() + 60):
                self.assertEqual(jobs.queue_health()["heartbeat"], "stale")
        self.assertEqual(jobs.queue_health()["heartbeat"], "inactive")
        jobs.stop_reviews()
        self.assertTrue(jobs.queue_health()["emergency_stop"])
