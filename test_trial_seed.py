import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import studio
from federation import shutdown
from make_trial import make_trial


class TrialSeed(unittest.IsolatedAsyncioTestCase):
    async def asyncTearDown(self):
        await shutdown()

    async def test_memory_import(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(
            patch.dict(os.environ, HOME=str(root), LGMS_AUDIO_ROOT=str(root))
        )
        src = root / "Test.band"
        src.mkdir()
        (src / "Data").write_bytes(b"fixture")
        work = studio.snapshot(str(src))["working"]
        await make_trial("Trial.mid")
        config = {"visualfart": {"allowed_tools": ["gb_import_midi"]}}
        with (
            patch.object(studio, "providers", return_value=config),
            patch.object(studio, "front", return_value=Path(work)),
            patch.object(studio, "request", return_value={"isError": False}) as request,
        ):
            result = await studio.invoke_tool(
                "visualfart",
                "gb_import_midi",
                {"path": "Trial.mid", "url": "https://example.invalid/"},
                work,
            )
            self.assertFalse(result["inserted_into_project"])
            self.assertEqual(result["destination"], "provider memory")
            request.assert_awaited_once_with(
                "visualfart", "gb_import_midi", {"path": str(root / "Trial.mid")}
            )
            (root / "bad.mid").write_bytes(b"invalid")
            with self.assertRaisesRegex(ValueError, "Standard MIDI"):
                await studio.invoke_tool(
                    "visualfart", "gb_import_midi", {"path": "bad.mid"}, work
                )
            self.assertEqual(request.await_count, 1)

    async def test_local_only(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(
            patch.dict(os.environ, HOME=str(root), LGMS_AUDIO_ROOT=str(root))
        )
        result = await make_trial("Trial.mid")
        self.assertTrue(result["verified"])
        self.assertEqual(result["metadata"]["tracks"], 5)
        path = root / "Trial.mid"
        raw = path.read_bytes()
        for track in ("Chords", "LGMS Bass", "LGMS Pluck", "LGMS Drums"):
            self.assertIn(track.encode(), raw)
        for channel in (1, 2, 9):
            self.assertIn(bytes([0x90 | channel, 60, 1]), raw)
        with self.assertRaises(ValueError):
            await make_trial("Trial.mid")
        self.assertEqual(path.read_bytes(), raw)
