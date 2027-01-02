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

from delivery_inventory import receipt, verify_delivery
from production import production_pass


@unittest.skipUnless(
    shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg required"
)
class Portable(unittest.IsolatedAsyncioTestCase):
    async def test_moved_delivery(self):
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client

        from desktop import package

        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(
            patch.dict(os.environ, HOME=str(root), LGMS_AUDIO_ROOT=str(root))
        )
        source = root / "Source.wav"
        wavfile.write(
            source, 24000, (3600 * np.sin(np.arange(120000) * 0.15)).astype(np.int16)
        )
        result = await asyncio.to_thread(production_pass, source.name)
        moved = Path(result["folder"]).rename(root / "Moved")
        source.rename(root / "Elsewhere.wav")
        sha = result["delivery"]["manifest_sha256"]
        _, config = package(root, "lgms-studio-mac")
        async with (
            stdio_client(StdioServerParameters(**config)) as streams,
            ClientSession(*streams) as client,
        ):
            await client.initialize()
            response = await client.call_tool(
                "verify_delivery", {"folder": "Moved", "expected_sha256": sha}
            )
            self.assertFalse(response.isError, response.content)
            data = response.structuredContent or json.loads(response.content[0].text)
            self.assertTrue(data["external_hash_checked"])
            for args in (
                {},
                {"expected_sha256": "0" * 64},
                {"expected_sha256": sha, "include_room": True},
            ):
                rejected = await client.call_tool(
                    "restore_inputs", {"delivery_folder": "Moved", **args}
                )
                self.assertTrue(rejected.isError)
            self.assertFalse(list(root.glob("LGMS-Restored-*")))
            restore = await client.call_tool(
                "restore_inputs", {"delivery_folder": "Moved", "expected_sha256": sha}
            )
            self.assertFalse(restore.isError, restore.content)
            recovered = restore.structuredContent or json.loads(restore.content[0].text)
            self.assertFalse(recovered["worker_hash_checked"])
            self.assertEqual(recovered["manifest_sha256"], sha)
            self.assertEqual(
                Path(recovered["files"]["source"]).read_bytes(),
                (root / "Elsewhere.wav").read_bytes(),
            )
            self.assertEqual(data["change_history"]["entries"], 1)
            row = json.loads((moved / data["change_history"]["path"]).read_text())
            self.assertEqual(row["kind"], "stereo")
            checked = await client.call_tool(
                "production_history", {"folder": "Moved", "expected_sha256": sha}
            )
            self.assertFalse(checked.isError, checked.content)
            history = checked.structuredContent or json.loads(checked.content[0].text)
            self.assertTrue(history["external_hash_checked"])
            self.assertFalse(history["release_approved"])
            self.assertEqual(
                history["runs"][0]["comparisons"][-1]["stage"], "mastering"
            )
            self.assertFalse(history["runs"][0]["legacy"])
            self.assertIn("Decision and evidence", (moved / "Report.html").read_text())
            self.assertIn("Mix history", (moved / "Report.html").read_text())
            self.assertTrue((moved / data["retained"]).is_file())
            self.assertFalse(data["release_approved"])
            self.assertEqual(
                data["verified_files"], result["delivery"]["verified_files"]
            )
        manifest = moved / "Production.json"
        raw = manifest.read_bytes()
        changed = json.loads(raw)
        changed["history"][-1]["stage"] = "wrong stage"
        manifest.write_text(json.dumps(changed))
        with self.assertRaisesRegex(ValueError, "recorded decisions"):
            verify_delivery("Moved")
        legacy = json.loads(raw)
        del legacy["change_history"], legacy["delivery"]["change_history"]
        del legacy["delivery"]["files"]["ChangeHistory.jsonl"]
        manifest.write_text(json.dumps(legacy))
        self.assertNotIn("change_history", verify_delivery("Moved"))
        manifest.write_bytes(raw + b" ")
        with self.assertRaisesRegex(ValueError, "manifest changed"):
            verify_delivery("Moved", sha)
        report = json.loads(raw)
        del report["delivery"]["files"]["Review/A.wav"]
        with self.assertRaisesRegex(ValueError, "changed before receipt"):
            receipt(moved, report)
        manifest.write_text(json.dumps(report))
        with self.assertRaisesRegex(ValueError, "inventory changed"):
            verify_delivery("Moved")
        manifest.write_bytes(raw)
        backup = moved / "Inputs/source.wav"
        backup.rename(moved / "copy.wav")
        backup.symlink_to(moved / "copy.wav")
        with self.assertRaisesRegex(ValueError, "linked"):
            verify_delivery("Moved", sha)
        (moved / "copy.wav").replace(backup)
        (moved / "Report.html").write_text("changed")
        with self.assertRaisesRegex(ValueError, "checksum mismatch"):
            verify_delivery("Moved", sha)
