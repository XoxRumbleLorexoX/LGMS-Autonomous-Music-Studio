import json
import os
import shutil
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

import numpy as np
from scipy.io import wavfile

import desktop
import federation
import studio
from projects import media, snapshot, verify_session


class Files(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        env = patch.dict(os.environ, LGMS_AUDIO_ROOT=str(self.root))
        env.start()
        self.addCleanup(env.stop)
        self.src = self.root / "Test.band"
        self.src.mkdir()
        (self.src / "ProjectData").write_bytes(b"test")
        tone = (12000*np.sin(2*np.pi*440*np.arange(48000*4)/48000)).astype("int16")
        wavfile.write(self.root / "test.wav", 48000, np.column_stack([tone, -tone]))

    def test_restore(self):
        working = snapshot("Test.band")["working"]
        (Path(working)/"ProjectData").write_bytes(b"changed")
        self.assertTrue(verify_session(working)["changed"])
        fresh = studio.restore_copy(working)
        self.assertFalse(verify_session(fresh["working"])["changed"])
        self.assertEqual((self.src/"ProjectData").read_bytes(), b"test")

    def test_tamper(self):
        record = snapshot("Test.band")
        (Path(record["backup"])/"ProjectData").write_bytes(b"changed")
        with self.assertRaises(ValueError):
            verify_session(record["working"])

    def test_paths(self):
        (self.src/"link").symlink_to(self.root/"test.wav")
        for path in ("Test.band/link2", "../outside"):
            with self.assertRaises(ValueError):
                media(path)
        with self.assertRaises(ValueError):
            snapshot("Test.band")

    def test_midi(self):
        note = dict(pitch=60, channel=0, start=0, duration=480, velocity=80)
        studio.generate_midi([note], "test.mid")
        self.assertTrue((self.root/"test.mid").read_bytes().startswith(b"MThd"))
        with self.assertRaises(FileExistsError):
            studio.generate_midi([note], "test.mid")

    def test_analysis(self):
        data = studio.profile("test.wav")
        self.assertTrue(data["phase_warning"])
        self.assertAlmostEqual(data["crest_db"], 3.01, places=1)
        self.assertAlmostEqual(studio.compare_versions("test.wav","test.wav")["delta_rms_db"], 0)

    @unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg required")
    def test_exports(self):
        for ext in ("wav", "mp3", "aiff", "m4a"):
            with self.subTest(ext=ext):
                name = "out." + ext
                result = studio.render_audio("test.wav", name, pan=0.1, compress=True,
                     reverb=True, delay_ms=40, bass_db=1, treble_db=-1, saturate=True,
                     fade_seconds=0.2, target_lufs=-16)
                self.assertLessEqual(abs(result["measurement"]["lufs"]+16), 0.5)
                self.assertLessEqual(result["measurement"]["dbtp"], -1)
        self.assertEqual(studio.render_queue([dict(source="test.wav",destination="out.wav")])[0]["error"],
                         "FileExistsError")


class Integration(unittest.IsolatedAsyncioTestCase):
    async def asyncTearDown(self):
        await federation.shutdown()

    async def test_real_bridge(self):
        names = {tool["name"] for tool in await studio.discover_tools("extao15")}
        self.assertEqual(len(names), 69)
        owner = federation.POOL["extao15"][2]
        spec = {"parts":[{"name":"Test","notes":[{"pitch":60,"start":0,"duration":1}]}]}
        reply = await studio.run_route("extao15:garageband_validate_score_spec", {"score_spec":spec})
        self.assertTrue(json.loads(reply["content"][0]["text"])["data"]["ok"])
        self.assertIs(owner, federation.POOL["extao15"][2])
        with self.assertRaises(ValueError):
            await studio.invoke_tool("extao15", "garageband_screenshot", {})

    async def test_package(self):
        with tempfile.TemporaryDirectory() as folder:
            archive, server = desktop.package(Path(folder))
            with zipfile.ZipFile(archive) as z:
                self.assertEqual(len(z.namelist()), 2)
            self.assertIn("validate_score_spec", (await desktop.probe(server))["groups"])

    async def test_wrong_document(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, LGMS_AUDIO_ROOT=folder):
            src = Path(folder)/"Original.band"
            src.mkdir()
            (src/"Data").write_text("test")
            work = snapshot(str(src))["working"]
            with patch.object(studio, "front", return_value=src), patch.object(studio, "request") as call, \
                 patch.object(studio, "providers", return_value={"visualfart":{"allowed_tools":["gb_save_project"]}}):
                with self.assertRaises(ValueError):
                    await studio.invoke_tool("visualfart","gb_save_project",{},work)
                call.assert_not_called()
