import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import studio
import projects


def mixer(names):
    rows = [{"track":i, "name":name, "volume":120, "pan":64} for i,name in enumerate(names,1)]
    return {"content":[{"type":"text","text":json.dumps(rows)}]}


class TrackOps(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        env = patch.dict(os.environ, LGMS_AUDIO_ROOT=str(self.root))
        env.start()
        self.addCleanup(env.stop)
        original = self.root/"Original.band"
        original.mkdir()
        (original/"Data").write_bytes(b"original")
        self.work = Path(studio.snapshot(str(original))["working"])
        (self.work/"Data").write_bytes(b"saved edits")

    async def run_action(self, tool, sequence, saved=True, enabled=True):
        config = {"yuta":{"allowed_tools":[tool,"set_mix"] if enabled else ["set_mix"]}}
        with patch.object(studio,"providers",return_value=config), \
             patch.object(studio,"front",return_value=self.work), \
             patch.object(studio,"require_saved",side_effect=None if saved else ValueError("unsaved")), \
             patch.object(studio,"request",side_effect=sequence) as send:
            self.send = send
            return await studio.run_route("yuta:"+tool,{"track":1,"name":"A"},str(self.work))

    async def test_duplicate(self):
        result = await self.run_action("duplicate_track_settings",[mixer("AB"),mixer("AB"),{},mixer("ACB")])
        self.assertEqual(result["affected_track"],2)
        self.assertEqual((Path(result["saved_checkpoint"])/"Data").read_bytes(),b"saved edits")
        self.assertTrue(studio.verify_session(str(self.work))["verified"])

    async def test_delete(self):
        result = await self.run_action("delete_track",[mixer("AB"),mixer("AB"),{},mixer("B")])
        self.assertEqual(result["track_count"],1)
        self.assertEqual(self.send.await_args_list[2].args,("yuta","delete_track",{"track":1,"name":"A"}))

    async def test_denied(self):
        with self.assertRaises(ValueError):
            await self.run_action("delete_track",[],enabled=False)
        self.send.assert_not_called()
        for names in ("A","AA","BA"):
            with self.assertRaises(ValueError):
                await self.run_action("delete_track",[mixer(names)])
            self.assertEqual(self.send.await_count,1)
        with self.assertRaisesRegex(ValueError,"unsaved"):
            await self.run_action("delete_track",[mixer("AB")],saved=False)
        self.assertEqual(self.send.await_count,1)
        self.assertFalse(list(self.work.parent.glob("BeforeTrack-*")))

    async def test_mismatch(self):
        with self.assertRaisesRegex(RuntimeError,"checkpoint"):
            await self.run_action("duplicate_track_settings",[mixer("AB"),mixer("BA")])
        self.assertEqual(self.send.await_count,2)
        with self.assertRaisesRegex(RuntimeError,"readback"):
            await self.run_action("delete_track",[mixer("AB"),mixer("AB"),{},mixer("A")])
        self.assertEqual(self.send.await_count,4)

    def test_saved_check(self):
        with patch("projects.subprocess.check_output",side_effect=[
                str(self.work),str(self.root/"Original.band"),subprocess.CalledProcessError(1,"osascript")]):
            projects.require_saved(self.work)
            for _ in range(2):
                with self.assertRaises(ValueError):
                    projects.require_saved(self.work)
