"""Exercise the real local MCP transport and one-shot worker with temporary PCM."""

import asyncio
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from scipy.io import wavfile

ROOT = Path(__file__).resolve().parent


@unittest.skipUnless(
    shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg required"
)
class InputTransport(unittest.IsolatedAsyncioTestCase):
    async def test_studio(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        env = {**os.environ, "HOME": str(root), "LGMS_AUDIO_ROOT": str(root)}
        source = root / "First.wav"
        x = np.random.default_rng(47).integers(-6000, 6000, 72000, dtype=np.int16)
        wavfile.write(source, 24000, x)
        wavfile.write(root / "Second.wav", 24000, np.roll(x, 41))
        saved = source.read_bytes()
        server = StdioServerParameters(
            command=sys.executable, args=[str(ROOT / "studio.py")], env=env
        )
        async with stdio_client(server) as streams, ClientSession(*streams) as client:
            await client.initialize()

            async def invoke(name, **kwargs):
                result = await client.call_tool(name, kwargs)
                self.assertFalse(result.isError, result.content)
                return result.structuredContent or json.loads(result.content[0].text)

            aligned = await invoke(
                "align_captures", first="First.wav", second="Second.wav"
            )
            self.assertEqual(aligned["second_delay_samples"], 41)
            self.assertEqual(aligned["residual_samples"], 0)
            job = (await invoke("enqueue_production", source="First.wav"))["job"]
            proc = await asyncio.create_subprocess_exec(
                sys.executable, str(ROOT / "jobs.py"), "--once", env=env
            )
            try:
                self.assertEqual(await asyncio.wait_for(proc.wait(), 180), 0)
            finally:
                if proc.returncode is None:
                    proc.terminate()
                    await proc.wait()
            status = await invoke("review_status", job=job)
            self.assertEqual(status["state"], "complete", status)
            report = await invoke("review_result", job=job)
            self.assertEqual(source.read_bytes(), saved)
            source.rename(root / "Moved.wav")
            recovered = await invoke("restore_inputs", job=job)
            self.assertEqual(recovered["sha256"], report["input_backups"])
            self.assertEqual(Path(recovered["files"]["source"]).read_bytes(), saved)
            self.assertFalse(source.exists())
