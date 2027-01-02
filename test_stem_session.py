import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
from scipy.io import wavfile

from bounce import digest
from stem_export import export_session_stems, verify_exported_stems
from stem_session import mix_stems, verify_stem_session

RATE = 24000


class Stems(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(
            patch.dict(os.environ, HOME=str(self.root), LGMS_AUDIO_ROOT=str(self.root))
        )
        self.paths = ["Drums.wav", "Lead.wav", "Room.wav"]
        self.x = np.arange(4 * RATE)
        self.signals = [
            (2500 * np.sin(self.x * f)).astype(np.int16) for f in (0.04, 0.11, 0.23)
        ]
        for name, x in zip(self.paths, self.signals, strict=True):
            wavfile.write(self.root / name, RATE, x)

    @unittest.skipUnless(
        shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg required"
    )
    def test_dry_headroom_and_channels(self):
        from bounce import inspect_audio, standard_pcm
        from engineering import pcm
        from production import _write
        from stem_session import save_dry_bundle, verify_dry_bundle

        root = self.root
        bed, voice = root / "Stereo.wav", root / "MonoLead.wav"
        wavfile.write(
            bed, RATE, np.column_stack((self.signals[0] * 10, self.signals[2] * 11))
        )
        wavfile.write(voice, RATE, self.signals[1] * 12)
        raw = root / "Raw.wav"
        _write(raw, RATE, pcm(bed)[1] + pcm(voice)[1])
        standard_pcm(raw, root / "Dry.wav", inspect_audio(raw))
        bundle = save_dry_bundle(root, bed, voice)
        self.assertLessEqual(verify_dry_bundle(root, bundle), 4e-7)
        self.assertLess(
            json.loads((root / "Editable/MixSession.json").read_text())[
                "output_trim_db"
            ],
            0,
        )
        wavfile.write(
            root / "Dry.wav", RATE, np.zeros((len(self.x), 2), dtype=np.int16)
        )
        with self.assertRaisesRegex(ValueError, "balance changed"):
            verify_dry_bundle(root, bundle)

    def test_print_controls(self):
        mix = mix_stems(
            self.paths,
            edits=[
                {"track": 1, "balance": -1, "automation": [[0, -9], [3, 0]]},
                {"track": 2, "balance": 1, "gain_db": -3},
                {"track": 3, "mute": True},
            ],
        )
        result = export_session_stems(mix["session"], mix["session_sha256"])
        root = Path(result["folder"])
        self.assertEqual(digest(root / "Stems.json"), result["manifest_sha256"])
        self.assertEqual(result["restore_bus_gain_db"], 0)
        self.assertTrue(result["external_hash_checked"])
        samples = []
        for track in result["tracks"]:
            dst = root / track["file"]
            self.assertEqual(digest(dst), track["sha256"])
            samples.append(wavfile.read(dst)[1].astype(float) / 2**31)
        self.assertFalse(samples[2].any())
        self.assertFalse(samples[0][:, 1].any())
        self.assertFalse(samples[1][:, 0].any())
        envelope = np.interp(self.x, [0, RATE * 3], [-9, 0])
        np.testing.assert_allclose(
            samples[0][:, 0],
            self.signals[0] / 32768 * 10 ** (envelope / 20),
            atol=2**-24,
            rtol=0,
        )
        np.testing.assert_allclose(
            sum(samples),
            wavfile.read(mix["mix"])[1] / 2**31,
            atol=result["tolerance"],
            rtol=0,
        )
        self.assertEqual(digest(Path(mix["session"])), mix["session_sha256"])
        self.assertNotEqual(export_session_stems(mix["session"])["folder"], str(root))

    def test_print_cancellation(self):
        for i, mult in enumerate([12, -11]):
            wavfile.write(self.root / self.paths[i], RATE, self.signals[0] * mult)
        mix = mix_stems(
            self.paths[:2], edits=[{"track": i, "gain_db": 12} for i in (1, 2)]
        )
        result = export_session_stems(mix["session"])
        self.assertGreater(result["restore_bus_gain_db"], 10)
        self.assertTrue(verify_exported_stems(result["folder"])["sum_checked"])
        audio = [
            wavfile.read(Path(result["folder"]) / t["file"])[1] / 2**31
            for t in result["tracks"]
        ]
        self.assertLess(max(np.max(abs(x)) for x in audio), 0.981)
        np.testing.assert_allclose(
            sum(audio) * 10 ** (result["restore_bus_gain_db"] / 20),
            wavfile.read(mix["mix"])[1] / 2**31,
            atol=5e-7,
            rtol=0,
        )

    def test_archived_export(self):
        mix = mix_stems(self.paths, edits=[{"track": 1, "balance": -0.4}])
        result = export_session_stems(mix["session"])
        folder = Path(result["folder"]).rename(self.root / "Moved")
        Path(mix["session"]).parent.rename(self.root / "Offline")
        before = {p: digest(p) for p in folder.rglob("*") if p.is_file()}
        check = verify_exported_stems("Moved", result["manifest_sha256"])
        self.assertEqual(check["verified_tracks"], 3)
        self.assertTrue(check["external_hash_checked"])
        self.assertTrue(check["sum_checked"])
        self.assertEqual(check["maximum_sample_error"], result["maximum_sample_error"])
        self.assertEqual(
            before, {p: digest(p) for p in folder.rglob("*") if p.is_file()}
        )
        manifest = folder / "Stems.json"
        data = json.loads(manifest.read_bytes())
        data["maximum_sample_error"] = 0.1
        manifest.write_text(json.dumps(data))
        with self.assertRaisesRegex(ValueError, "manifest checksum"):
            verify_exported_stems("Moved", result["manifest_sha256"])
        with self.assertRaisesRegex(ValueError, "measurements"):
            verify_exported_stems("Moved")
        data["maximum_sample_error"] = result["maximum_sample_error"]
        data["format"] = "LGMS-Printed-1"
        for key in ("reference", "session_replay_error"):
            del data[key]
        manifest.write_text(json.dumps(data))
        (folder / "Reference").rename(self.root / "LegacyNoReference")
        legacy = verify_exported_stems("Moved", digest(manifest))
        self.assertFalse(legacy["sum_checked"])
        self.assertIsNone(legacy["maximum_sample_error"])
        self.assertEqual(legacy["verified_tracks"], 3)

    def test_export_reference_and_tracks(self):
        mix = mix_stems(self.paths)
        result = export_session_stems(mix["session"])
        folder = Path(result["folder"])
        manifest = folder / "Stems.json"
        track = folder / "Track-01.wav"
        reference = folder / result["reference"]
        saved = reference.rename(self.root / "Saved.wav")
        reference.symlink_to(saved)
        with self.assertRaisesRegex(ValueError, "linked"):
            verify_exported_stems(str(folder))
        saved.replace(reference)
        with reference.open("r+b") as out:
            out.seek(-4, 2)
            out.write(b"\x00\x00\x00\x70")
        with self.assertRaisesRegex(ValueError, "reference changed"):
            verify_exported_stems(str(folder))
        data = json.loads(manifest.read_text())
        data["mix_sha256"] = digest(reference)
        manifest.write_text(json.dumps(data))
        with self.assertRaisesRegex(ValueError, "do not reproduce"):
            verify_exported_stems(str(folder))
        with track.open("ab") as out:
            out.write(b"changed")
        with self.assertRaisesRegex(ValueError, "Stem checksum"):
            verify_exported_stems(str(folder))
        (folder / "OldMix.wav").touch()
        with self.assertRaisesRegex(ValueError, "Unexpected or missing"):
            verify_exported_stems(str(folder))

    def test_print_guards(self):
        import stem_export

        mix = mix_stems(self.paths)
        with self.assertRaisesRegex(ValueError, "checksum"):
            export_session_stems(mix["session"], "a" * 64)
        with (
            patch.object(
                stem_export.shutil,
                "disk_usage",
                return_value=shutil._ntuple_diskusage(100, 100, 0),
            ),
            self.assertRaisesRegex(ValueError, "space"),
        ):
            export_session_stems(mix["session"])
        real = stem_export._print_track

        def corrupt(dst, *args):
            sha = real(dst, *args)
            with dst.open("r+b") as f:
                f.seek(-1, 2)
                f.write(b"\x55")
            return sha

        with (
            patch.object(stem_export, "_print_track", side_effect=corrupt),
            self.assertRaisesRegex(ValueError, "samples changed"),
        ):
            export_session_stems(mix["session"])
        self.assertFalse(list(self.root.glob("LGMS-Stems-*/Stems.json")))

    def test_version(self):
        before = [digest(self.root / n) for n in self.paths]
        mix = mix_stems(
            self.paths,
            edits=[
                {"track": 1, "balance": -1},
                {
                    "track": 2,
                    "balance": 1,
                    "gain_db": -3,
                    "automation": [[0, -9], [2, 3], [4, 0]],
                },
                {"track": 3, "mute": True},
            ],
        )
        self.assertEqual(mix["channels"], 2)
        y = wavfile.read(mix["mix"])[1] / 2**31
        np.testing.assert_allclose(y[:, 0], self.signals[0] / 32768, atol=1e-9)
        gain = 10 ** (np.interp(self.x / RATE, [0, 2, 4], [-12, 0, -3]) / 20)
        np.testing.assert_allclose(y[:, 1], self.signals[1] / 32768 * gain, atol=1e-9)
        folder = Path(mix["session"]).parent
        saved = {p.name: digest(p) for p in folder.iterdir()}
        alt = mix_stems(
            session=mix["session"],
            edits=[{"track": 3, "mute": False}],
            expected_sha256=mix["session_sha256"],
        )
        self.assertEqual(alt["parent_session_sha256"], mix["session_sha256"])
        self.assertNotEqual(alt["mix_sha256"], mix["mix_sha256"])
        self.assertEqual(saved, {p.name: digest(p) for p in folder.iterdir()})
        self.assertEqual(before, [digest(self.root / n) for n in self.paths])
        moved = folder.rename(self.root / "Moved")
        replay = mix_stems(
            session=str(moved / "MixSession.json"),
            expected_sha256=mix["session_sha256"],
        )
        self.assertEqual(mix["mix_sha256"], replay["mix_sha256"])

    def test_headroom_and_stereo(self):
        loud = np.full((RATE, 2), [26000, -14000], np.int16)
        for path in self.paths:
            wavfile.write(self.root / path, RATE, loud)
        result = mix_stems(self.paths)
        self.assertLess(result["output_trim_db"], 0)
        data = wavfile.read(result["mix"])[1] / 2**31
        np.testing.assert_allclose(data[0], [0.98, -0.98 * 14 / 26], atol=1e-9)
        self.assertFalse(result["release_approved"])
        self.assertEqual(
            mix_stems(session=result["session"])["mix_sha256"], result["mix_sha256"]
        )

    def test_in_memory_verification(self):
        mix = mix_stems(self.paths, edits=[{"track": 1, "balance": 0.25}])
        session = Path(mix["session"])
        info = verify_stem_session(str(session), mix["session_sha256"])
        self.assertEqual(info["maximum_sample_error"], 0)
        self.assertTrue(info["external_hash_checked"])
        data = json.loads(session.read_text())
        data["tracks"][1]["controls"]["gain_db"] = -6
        session.write_text(json.dumps(data))
        with self.assertRaisesRegex(ValueError, "reproduce"):
            verify_stem_session(str(session))
        Path(mix["mix"]).write_bytes(b"altered")
        with self.assertRaisesRegex(ValueError, "Rendered mix changed"):
            verify_stem_session(str(session))

    def test_tamper(self):
        result = mix_stems(self.paths)
        session = Path(result["session"])
        with self.assertRaisesRegex(ValueError, "checksum"):
            mix_stems(session=str(session), expected_sha256="changed")
        path = session.parent / "Stem-01.wav"
        path.write_bytes(b"altered")
        with self.assertRaisesRegex(ValueError, "media changed"):
            mix_stems(session=str(session))
        data = json.loads(session.read_text())
        data["tracks"][0]["file"] = "../Drums.wav"
        session.write_text(json.dumps(data))
        with self.assertRaisesRegex(ValueError, "media names"):
            mix_stems(session=str(session))

    def test_guards(self):
        for edit in (
            {"track": 1, "balance": 2},
            {"track": 2, "gain_db": float("nan")},
            {"track": 0, "mute": True},
            {"track": 1, "automation": [[0, 1], [0, 2]]},
            {"track": 1, "automation": [[5, 1]]},
            {"track": 2, "source": "other.wav"},
        ):
            with self.assertRaises(ValueError):
                mix_stems(self.paths, edits=[edit])
        with self.assertRaisesRegex(ValueError, "distinct"):
            mix_stems(self.paths * 2)
        wavfile.write(self.root / self.paths[0], RATE, self.signals[0][:-1])
        with self.assertRaisesRegex(ValueError, "Align"):
            mix_stems(self.paths)
        self.assertFalse(list(self.root.glob("LGMS-Mix-*")))

    @unittest.skipUnless(
        shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg required"
    )
    def test_portable_production(self):
        from delivery_inventory import verify_delivery
        from production import production_pass

        result = production_pass(self.paths[0], vocal=self.paths[1], vocal_chain="dry")
        source = Path(result["folder"])
        moved = source.rename(self.root / "Production")
        receipt = verify_delivery(str(moved), result["delivery"]["manifest_sha256"])
        session = moved / receipt["stem_session"]
        check = verify_stem_session(str(session), receipt["stem_session_sha256"])
        self.assertLessEqual(check["maximum_sample_error"], 2e-7)
        exported = export_session_stems(str(moved), receipt["manifest_sha256"])
        self.assertEqual(exported["session_sha256"], receipt["stem_session_sha256"])
        self.assertEqual(exported["production_sha256"], receipt["manifest_sha256"])
        self.assertLessEqual(exported["maximum_sample_error"], exported["tolerance"])
        version = mix_stems(
            session=str(session), expected_sha256=receipt["stem_session_sha256"]
        )
        original = wavfile.read(moved / "VocalMix.wav")[1] / 2**31
        replay = wavfile.read(version["mix"])[1] / 2**31
        np.testing.assert_allclose(original, replay, atol=2e-7, rtol=0)
        self.assertIn('href="MixSession.json"', (moved / "Report.html").read_text())
        session.write_text("{}")
        with self.assertRaisesRegex(ValueError, "checksum mismatch"):
            verify_delivery(str(moved))


class Transport(unittest.IsolatedAsyncioTestCase):
    async def test_mcp(self):
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client

        from desktop import package

        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(
            patch.dict(os.environ, HOME=str(root), LGMS_AUDIO_ROOT=str(root))
        )
        for i in (1, 2):
            wavfile.write(root / f"{i}.wav", RATE, np.full(RATE, i * 1024, np.int16))
        _, config = package(root, "lgms-studio-mac")
        async with (
            stdio_client(StdioServerParameters(**config)) as streams,
            ClientSession(*streams) as client,
        ):
            await client.initialize()
            response = await client.call_tool(
                "mix_stems",
                {"sources": ["1.wav", "2.wav"], "edits": [{"track": 2, "mute": True}]},
            )
            self.assertFalse(response.isError, response.content)
            result = response.structuredContent or json.loads(response.content[0].text)
            self.assertTrue(np.all(wavfile.read(result["mix"])[1] == 1024 * 65536))
            self.assertTrue(Path(result["session"]).is_file())
            printed = await client.call_tool(
                "export_session_stems",
                {
                    "session": result["session"],
                    "expected_sha256": result["session_sha256"],
                },
            )
            self.assertFalse(printed.isError, printed.content)
            data = printed.structuredContent or json.loads(printed.content[0].text)
            self.assertEqual(data["pcm_bits"], 24)
            self.assertTrue(data["tracks"][1]["muted"])
            self.assertFalse(data["release_approved"])
            checked = await client.call_tool(
                "verify_exported_stems",
                {"folder": data["folder"], "expected_sha256": data["manifest_sha256"]},
            )
            self.assertFalse(checked.isError, checked.content)
            proof = checked.structuredContent or json.loads(checked.content[0].text)
            self.assertTrue(proof["external_hash_checked"] and proof["sum_checked"])
            verified = await client.call_tool(
                "verify_stem_session",
                {
                    "session": result["session"],
                    "expected_sha256": result["session_sha256"],
                },
            )
            self.assertFalse(verified.isError, verified.content)
            self.assertTrue(
                (verified.structuredContent or json.loads(verified.content[0].text))[
                    "verified"
                ]
            )
