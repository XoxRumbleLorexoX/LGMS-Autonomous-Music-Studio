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
            actions = {item.name: item for item in (await client.list_tools()).tools}
            self.assertIn("acceptance_preflight", actions)
            self.assertIn("project_pass_status", actions)
            self.assertIn("transition_comparison", actions)
            self.assertIn("enqueue_transition_choice", actions)
            refused = await client.call_tool(
                "enqueue_transition_choice", {"trial": "missing"}
            )
            self.assertTrue(refused.isError)
            self.assertNotIn("record", actions)
            rejected = await client.call_tool(
                "acceptance_preflight", {"working": "First.wav", "job": "unknown"}
            )
            self.assertTrue(rejected.isError)

            async def invoke(name, **kwargs):
                result = await client.call_tool(name, kwargs)
                self.assertFalse(result.isError, result.content)
                return result.structuredContent or json.loads(result.content[0].text)

            self.assertEqual(
                (await invoke("project_pass_status"))["working_copies"], []
            )
            aligned = await invoke(
                "align_captures", first="First.wav", second="Second.wav"
            )
            self.assertEqual(aligned["second_delay_samples"], 41)
            self.assertEqual(aligned["residual_samples"], 0)
            args = {"source": "First.wav", "request_id": "disconnected-1"}
            job = (await invoke("enqueue_production", **args))["job"]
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
            retry = await invoke("enqueue_production", **args)
            self.assertEqual(retry, {"job": job, "existing": True, "state": "complete"})
            prior = await invoke("submission_status", request_id=args["request_id"])
            self.assertEqual(prior["job"], job)
            self.assertEqual(prior["state"], "complete")
            recovered = await invoke("restore_inputs", job=job)
            self.assertEqual(recovered["sha256"], report["input_backups"])
            self.assertEqual(Path(recovered["files"]["source"]).read_bytes(), saved)
            self.assertFalse(source.exists())
            archive = Path(status["folder"]).rename(root / "Archived")
            failed = await client.call_tool(
                "restore_inputs",
                {"job": job, "delivery_folder": str(archive), "include_session": True},
            )
            self.assertTrue(failed.isError)
            self.assertEqual(len(list(root.glob("LGMS-Restored-*"))), 1)
            recovered = await invoke(
                "restore_inputs", job=job, delivery_folder="Archived"
            )
            self.assertEqual(Path(recovered["files"]["source"]).read_bytes(), saved)
            self.assertEqual(
                recovered["manifest_sha256"], status["recorded_manifest_sha256"]
            )

    async def test_selective_mix(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        env = {**os.environ, "HOME": str(root), "LGMS_AUDIO_ROOT": str(root)}
        t = np.arange(96000) / 24000
        bed = (
            5500 * np.sin(2 * np.pi * 2500 * t) + 4500 * np.sin(2 * np.pi * 75 * t)
        ).astype("int16")
        lead = (1650 * np.sin(2 * np.pi * 2650 * t)).astype("int16")
        lead[:24000] = 0
        wavfile.write(root / "Bed.wav", 24000, bed)
        wavfile.write(root / "Lead.wav", 24000, lead)
        server = StdioServerParameters(
            command=sys.executable, args=[str(ROOT / "studio.py")], env=env
        )
        async with stdio_client(server) as streams, ClientSession(*streams) as client:
            await client.initialize()
            result = await client.call_tool(
                "production_pass", {"source": "Bed.wav", "vocal": "Lead.wav"}
            )
            self.assertFalse(result.isError, result.content)
            report = result.structuredContent or json.loads(result.content[0].text)
            self.assertEqual(report["vocal"]["processor"], "selective")
            self.assertEqual(report["vocal"]["bands"][2]["event_count"], 1)
            self.assertFalse(report["release_approved"])
            self.assertEqual(report["outcomes"]["alert_count"], 0)
            sr, out = wavfile.read(Path(report["folder"]) / "Backing.wav")
            self.assertEqual(sr, 24000)
            self.assertEqual(out.shape, bed.shape)
            _, original = wavfile.read(root / "Bed.wav")
            np.testing.assert_array_equal(original, bed)
            span = slice(sr * 2, sr * 3)
            before = np.abs(np.fft.rfft(bed[span] / 2**15))
            after = np.abs(np.fft.rfft(out[span] / 2**31))
            for hz, expected in ((75, 0), (2500, -2.5)):
                self.assertAlmostEqual(
                    20 * np.log10(after[hz] / before[hz]), expected, delta=0.01
                )
