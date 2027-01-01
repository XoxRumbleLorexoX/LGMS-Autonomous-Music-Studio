import os
import shutil
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

import numpy as np
from scipy.io import wavfile
from release import release_check, scan


class Release(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        env = patch.dict(os.environ, LGMS_AUDIO_ROOT=str(self.root))
        env.start()
        self.addCleanup(env.stop)
        self.signal = (3000*np.sin(np.arange(48000*4)*2*np.pi*440/48000)).astype("int16")
        self.write("a.wav",self.signal,self.signal)

    def write(self,name,left,right):
        wavfile.write(self.root/name,48000,np.column_stack((left,right)))

    def test_24bit(self):
        with wave.open(str(self.root/"24.wav"),"wb") as f:
            f.setparams((1,3,8000,0,"NONE","PCM"))
            f.writeframes(bytes.fromhex("ffff7f000080")*4000)
        data = scan(self.root/"24.wav")
        self.assertEqual(data["full_scale_samples"],8000)
        self.assertAlmostEqual(data["dc_offset"][0],-1/2**24)

    @unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg required")
    def test_real_meters(self):
        self.write("b.wav",self.signal*2,self.signal*2)
        result = release_check("a.wav","b.wav")
        self.assertEqual(result["technical_status"],"pass")
        self.assertFalse(result["release_approved"])
        self.assertAlmostEqual(result["candidate"]["lufs"]-result["source"]["lufs"],6,delta=.2)

    @patch("release.loudness",return_value={"lufs":-17,"dbtp":-2,"lra":4})
    def test_issues(self, meter):
        x = self.signal.copy()
        x[48000:115200] = 0
        self.write("b.wav",x,-x)
        result = release_check("a.wav","b.wav")
        self.assertEqual(result["technical_status"],"review")
        self.assertIn("new internal quiet gap",result["review"])
        self.assertLess(result["candidate"]["correlation"],-.99)
        self.write("b.wav",x[:-1000],x[:-1000]*0)
        result = release_check("a.wav","b.wav",-14,-3)
        self.assertEqual(len(result["failures"]),4)
        self.assertEqual(result["technical_status"],"fail")

    def test_reject(self):
        with self.assertRaises(ValueError):
            release_check("a.wav","a.wav")
        (self.root/"broken.wav").write_bytes((self.root/"a.wav").read_bytes()[:-4])
        with self.assertRaisesRegex(ValueError,"Truncated"):
            scan(self.root/"broken.wav")
