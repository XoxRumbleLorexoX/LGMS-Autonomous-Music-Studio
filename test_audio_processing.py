import tempfile
import unittest
import wave
import struct
from pathlib import Path
from audio_processing import normalize

class ProcessingTest(unittest.TestCase):
    def test_normalize(self):
        with tempfile.TemporaryDirectory() as tmp:
            src, dst = Path(tmp)/"in.wav", Path(tmp)/"out.wav"
            with wave.open(str(src),"wb") as w:
                w.setparams((1,2,8000,0,"NONE","not compressed"))
                w.writeframes(struct.pack("<hh",1000,-1000))
            original = src.read_bytes()
            normalize(src,dst,0)
            with wave.open(str(dst),"rb") as w:
                self.assertEqual(struct.unpack("<hh",w.readframes(2)),(32767,-32767))
            with self.assertRaises(FileExistsError):
                normalize(src,dst)
            self.assertEqual(src.read_bytes(),original)
