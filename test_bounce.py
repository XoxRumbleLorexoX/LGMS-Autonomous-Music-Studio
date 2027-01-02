import hashlib
import json
import os
import shutil
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

import numpy as np
from scipy.io import wavfile
import bounce
from engineering import render_audio


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg required")
class Master(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        env = patch.dict(os.environ, LGMS_AUDIO_ROOT=str(self.root))
        env.start()
        self.addCleanup(env.stop)
        self.src = self.root/"test.wav"
        self.dst = self.root/"out.wav"
        x = np.arange(44100*5)
        tone = (4500*np.sin(x*2*np.pi*440/44100)).astype("int16")
        wavfile.write(self.src,44100,np.column_stack((tone,tone)))

    def test_aiff(self):
        path = self.root/"GarageBand bounce.aiff"
        render_audio(str(self.src),str(path))
        original = path.read_bytes()
        result = bounce.master_bounce(str(path),str(self.dst))
        self.assertEqual(original,path.read_bytes())
        self.assertEqual(result["decision"], "mastered")
        self.assertFalse(result["release_approved"])
        review = Path(result["review"]["folder"])
        report = json.loads((review / "Review.json").read_text())
        self.assertEqual(report["input_sha256"], hashlib.sha256(original).hexdigest())
        self.assertLessEqual(abs(report["previews"]["A"]["lufs"] - report["previews"]["B"]["lufs"]), 0.2)
        self.assertFalse(self.dst.samefile(review / "Candidate.wav"))
        self.assertEqual(self.dst.read_bytes(), (review / "Candidate.wav").read_bytes())
        self.assertEqual(result["output_sha256"],hashlib.sha256(self.dst.read_bytes()).hexdigest())
        self.assertLessEqual(abs(result["after"]["lufs"]+16),0.5)
        self.assertLessEqual(result["after"]["dbtp"],-1)
        with wave.open(str(self.dst),"rb") as w:
            self.assertEqual((w.getnchannels(),w.getsampwidth(),w.getframerate()),(2,3,44100))
            self.assertAlmostEqual(w.getnframes()/44100,5,delta=0.01)

    def test_compliant_copy(self):
        target = bounce.loudness(str(self.src))["lufs"]
        result = bounce.master_bounce("test.wav", "out.wav", target)
        self.assertEqual(result["decision"], "unchanged")
        self.assertEqual(result["passes"], 0)
        review = Path(result["review"]["folder"])
        self.assertEqual(self.dst.read_bytes(), (review / "Premaster.wav").read_bytes())

    def test_reversed_image_withholds_destination(self):
        t = np.arange(4 * 44100) / 44100
        mid = 2000 * np.sin(2 * np.pi * 440 * t)
        side = 700 * np.sin(2 * np.pi * 910 * t)
        x = np.column_stack((mid + side, mid - side)).astype("int16")
        wavfile.write(self.src, 44100, x)
        original = self.src.read_bytes()
        target = bounce.loudness(str(self.src))["lufs"] + 6.02

        def swap(source, filters, *args):
            wavfile.write(args[-1], 44100, 2 * x[:, ::-1])

        with patch("selection.ffmpeg", side_effect=swap):
            result = bounce.master_bounce("test.wav", "out.wav", target)
        self.assertEqual(result["decision"], "held")
        self.assertIsNone(result["output"])
        self.assertIsNone(result["output_sha256"])
        self.assertFalse(self.dst.exists())
        self.assertEqual(self.src.read_bytes(), original)
        review = result["review"]
        self.assertEqual(review["selected_file"], "Premaster.wav")
        self.assertEqual(review["failures"], [])
        self.assertIn("stereo side reversal", {e["issue"] for e in review["trials"][0]["events"]})
        for name in ("Premaster.wav", "Candidate.wav", "A.wav", "B.wav", "Review.json"):
            self.assertTrue((Path(review["folder"]) / name).is_file())

    def test_existing_and_silence(self):
        self.dst.write_bytes(b"existing")
        with self.assertRaises(FileExistsError):
            bounce.master_bounce("test.wav","out.wav")
        self.assertEqual(self.dst.read_bytes(),b"existing")
        wavfile.write(self.root/"silent.wav",44100,np.zeros(44100*4,dtype="int16"))
        with self.assertRaises(ValueError):
            bounce.master_bounce("silent.wav","silent-master.wav")
        self.assertFalse((self.root/"silent-master.wav").exists())

    def test_failed_final_meter(self):
        original = self.src.read_bytes()
        with patch.object(bounce,"loudness",return_value={"lufs":-16,"dbtp":0}):
            with self.assertRaisesRegex(ValueError,"peak tolerance"):
                bounce.master_bounce("test.wav","out.wav")
        self.assertEqual(original,self.src.read_bytes())
        self.assertEqual(list(self.root.iterdir()), [self.src])

    def test_changed_input(self):
        measure = bounce.loudness

        def changed(path):
            self.src.write_bytes(b"modified during final verification")
            return measure(path)

        with patch.object(bounce, "loudness", side_effect=changed):
            with self.assertRaisesRegex(ValueError,"Source changed"):
                bounce.master_bounce("test.wav","out.wav")
        self.assertFalse(self.dst.exists())


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg required")
class Export(unittest.IsolatedAsyncioTestCase):
    async def test_guarded_export(self):
        import asyncio
        import studio

        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, LGMS_AUDIO_ROOT=tmp):
            project = Path(tmp)/"Demo.band"
            project.mkdir()
            (project/"ProjectData").write_bytes(b"original")
            work = Path(studio.snapshot(str(project))["working"])
            tone = (4000*np.sin(2*np.pi*440*np.arange(48000*4)/48000)).astype("int16")
            wavfile.write(Path(tmp)/"fixture.wav",48000,tone)

            async def fake_export(provider, tool, args):
                self.assertEqual((provider,tool),("visualfart","gb_export_song"))
                self.assertEqual(args["format"],"aiff")
                dest = Path(args["directory"])/(args["filename"]+".aif")
                await asyncio.to_thread(render_audio, "fixture.wav", str(dest))
                return {"isError":False}

            with patch.object(studio,"providers",return_value={"visualfart":{"allowed_tools":["gb_export_song"]}}), \
                 patch.object(studio,"front",return_value=work), patch.object(studio,"request",side_effect=fake_export):
                result = await studio.export_master(str(work))
                self.assertTrue(result["session"]["verified"])
                self.assertTrue(Path(result["bounce"]).is_file())
                self.assertTrue(Path(result["master"]["output"]).is_file())
                self.assertEqual((project/"ProjectData").read_bytes(),b"original")
                with patch.object(studio,"request",return_value={"isError":False}), \
                     self.assertRaisesRegex(RuntimeError,"last-used export folder"):
                    await studio.export_master(str(work))
