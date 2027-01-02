import asyncio
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
from scipy.io import wavfile

import studio
from engineering import render_audio
from test_session_music import fixture


@unittest.skipUnless(all(shutil.which(t) for t in ("node","ffmpeg","ffprobe")), "Media tools required")
class Review(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        env = patch.dict(os.environ, HOME=str(self.root), LGMS_AUDIO_ROOT=str(self.root))
        env.start()
        self.addCleanup(env.stop)
        self.src = self.root/"Artist's copy.band"
        data = self.src/"Alternatives/000/ProjectData"
        data.parent.mkdir(parents=True)
        data.write_bytes(fixture())
        self.config = {"visualfart":{"allowed_tools":["gb_open_project","gb_export_song"]}}

    async def asyncTearDown(self):
        await studio.shutdown()

    async def test_workflow(self):
        from test_accompaniment import chords
        (self.src/"Alternatives/000/ProjectData").write_bytes(chords())
        active = None
        tone = (3500*np.sin(2*np.pi*440*np.arange(44100*5)/44100)).astype("int16")
        wavfile.write(self.root/"tone.wav",44100,tone)
        async def provider(name,tool,args):
            nonlocal active
            self.assertTrue(studio.gate.locked())
            if tool == "gb_open_project":
                active = Path(args["path"])
                self.assertNotEqual(active,self.src)
                self.assertTrue(studio.verify_session(str(active))["verified"])
            else:
                self.assertEqual(tool,"gb_export_song")
                await asyncio.to_thread(render_audio,"tone.wav",str(active.parent/(args["filename"]+".aiff")))
            return {"isError":False}
        with patch.object(studio,"front",side_effect=lambda:active), \
             patch.object(studio,"providers",return_value=self.config), \
             patch.object(studio,"request",side_effect=provider):
            result = await studio.project_production_pass(str(self.src), arrangement_key="C major", feel="learn")
        self.assertEqual(result["arrangement"]["region"],1)
        self.assertFalse(result["arrangement"]["included_in_bounce"])
        self.assertEqual(result["arrangement"]["sketch"]["feel"],"sparse")
        self.assertTrue(Path(result["arrangement"]["sketch"]["output"]).is_file())
        self.assertTrue((Path(result["production"]["folder"])/"Production.json").is_file())
        self.assertTrue(result["session"]["verified"])
        directory = Path(result["audition"]["folder"])
        local_review = Path(result["production"]["folder"]) / "Review"
        self.assertNotEqual(local_review, directory)
        for name in ("A.wav", "B.wav", "Review.json"):
            self.assertEqual((local_review / name).read_bytes(), (directory / name).read_bytes())
        report = json.loads((directory/"Review.json").read_text())
        self.assertFalse(report["release_approved"])
        self.assertLessEqual(abs(report["previews"]["A"]["lufs"]-report["previews"]["B"]["lufs"]),.2)
        for f in ("A","B","Premaster","Candidate"):
            self.assertTrue((directory/(f+".wav")).is_file())

    async def test_denied(self):
        with patch.object(studio,"providers",return_value={}),patch.object(studio,"front") as front:
            with self.assertRaises(ValueError):
                await studio.project_audition(str(self.src))
            front.assert_not_called()
        with patch.object(studio,"providers",return_value=self.config),patch.object(studio,"front",return_value=self.src):
            with self.assertRaises(ValueError):
                await studio.project_audition(str(self.src))
        self.assertFalse((self.root/"LGMS-Sessions").exists())

    async def test_open_failed(self):
        with patch.object(studio,"providers",return_value=self.config),patch.object(studio,"front",return_value=None), \
             patch.object(studio,"request",return_value={"isError":True}) as request:
            with self.assertRaisesRegex(RuntimeError,"Open unconfirmed"):
                await studio.project_audition(str(self.src))
            self.assertEqual(request.await_count,1)
