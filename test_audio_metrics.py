import tempfile
import unittest
import wave
import struct
from pathlib import Path
from audio_metrics import measure

class MetricsTest(unittest.TestCase):
    def test_pcm(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "test.wav"
            with wave.open(str(path), "wb") as w:
                w.setparams((1, 2, 8000, 0, "NONE", "not compressed"))
                w.writeframes(struct.pack("<hhhh", 0, 16384, -16384, -32768))
            result = measure(path)
            self.assertEqual(result["peak_dbfs"], 0)
            self.assertEqual(result["full_scale_samples"], 1)
            self.assertEqual(result["sample_rate"], 8000)
            self.assertAlmostEqual(result["dc_offset"], -0.25)
if __name__ == "__main__":
    unittest.main()
