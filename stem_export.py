"""Print verified LGMS mixer controls to aligned 24-bit PCM files."""

import hashlib
import json
import math
import shutil
import tempfile
import wave
from pathlib import Path

import numpy as np
from scipy.io import wavfile

from bounce import digest
from projects import media
from stem_session import _blocks, _load, verify_stem_session

UNIT = 2**23
BLOCK = 65536
REFERENCE = "Reference/Session.wav"


def _render(src, control, shape):
    rate, frames, channels = shape
    if control["mute"]:
        for start in range(0, frames, BLOCK):
            yield np.zeros((min(BLOCK, frames - start), channels))
    else:
        for _, samples in _blocks(src, control, rate, frames, channels, BLOCK):
            yield samples


def _print_track(dst, shape, samples, gain):
    rate, frames, channels = shape
    pcm_hash = hashlib.sha256()
    with dst.open("xb") as stream, wave.open(stream, "wb") as out:
        out.setparams((channels, 3, rate, frames, "NONE", "PCM"))
        for block in samples:
            values = np.rint(block * (gain * UNIT))
            if not np.all(np.abs(values) < UNIT):
                raise ValueError("Stem would clip")
            raw = values.astype("<i4").view("u1").reshape(-1, 4)[:, :3].tobytes()
            pcm_hash.update(raw)
            out.writeframesraw(raw)
    return pcm_hash.hexdigest()


def _readback(path, shape, expected_pcm, total, muted=False):
    rate, frames, channels = shape
    check = hashlib.sha256()
    with wave.open(str(path), "rb") as audio:
        if audio.getparams()[:4] != (channels, 3, rate, frames):
            raise ValueError("Exported stem geometry changed")
        for start in range(0, frames, BLOCK):
            size = min(BLOCK, frames - start)
            raw = audio.readframes(size)
            if len(raw) != size * channels * 3:
                raise ValueError("Truncated stem export")
            if muted and raw.count(b"\x00") != len(raw):
                raise ValueError("Muted stem is not silent")
            check.update(raw)
            # Sign-extend little-endian 24-bit samples without rounding.
            packed = np.zeros((size * channels, 4), dtype="u1")
            packed[:, 1:] = np.frombuffer(raw, dtype="u1").reshape(-1, 3)
            total[start : start + size] += (
                packed.view("<i4").reshape(size, channels) >> 8
            )
    if expected_pcm is not None and check.hexdigest() != expected_pcm:
        raise ValueError("Stem samples changed during export")


def _compare(mix, shape, total, count, pad, replay_error):
    rate, frames, channels = shape
    with wave.open(str(mix), "rb") as audio:
        if audio.getparams()[:4] != (channels, 4, rate, frames):
            raise ValueError("Unexpected stem reference geometry")
    _, actual = wavfile.read(mix, mmap=True)
    if actual.dtype != np.int32:
        raise ValueError("Expected a 32-bit PCM reference")
    actual = actual.reshape(frames, channels)
    residual = 0.0
    for start in range(0, frames, BLOCK):
        chunk = slice(start, start + BLOCK)
        error = total[chunk] / (UNIT * pad) - actual[chunk].astype(np.float64) / 2**31
        residual = max(residual, float(np.max(np.abs(error))))
    tolerance = replay_error + count / (2 * UNIT * pad) + 2**-32 + 1e-12
    if residual > tolerance:
        raise ValueError("Printed stems do not reproduce the session mix")
    return residual, tolerance


def export_session_stems(session: str, expected_sha256: str = "") -> dict:
    """Print 2–16 post-fader 24-bit WAV stems in a new local folder. Supply a production folder to use its retained session, or a MixSession.json file directly. Use the saved Production.json or session hash respectively. Check the sum against the session mix before mastering. Apply restore_bus_gain_db once to the summed bus for comparison. No GarageBand edits."""
    file = media(session)
    manifest_hash = None
    session_hash = expected_sha256
    if file.is_dir():
        from delivery_inventory import verify_delivery

        receipt = verify_delivery(str(file), expected_sha256)
        if not receipt.get("stem_session"):
            raise ValueError("This delivery has no editable stem session")
        manifest_hash = receipt["manifest_sha256"]
        session_hash = receipt["stem_session_sha256"]
        file = media(file / receipt["stem_session"])
    verified = verify_stem_session(str(file), session_hash)
    paths, controls, sha, data = _load(file, verified["session_sha256"])
    shape = verified["rate"], verified["frames"], verified["channels"]
    rate, frames, channels = shape
    base = media(".")
    if (
        shutil.disk_usage(base).free
        < frames * channels * 3 * len(paths)
        + Path(verified["mix"]).stat().st_size
        + 2000000
    ):
        raise ValueError("Insufficient space for printed stems")
    pairs = list(zip(paths, controls, strict=True))
    # Opposing tracks may cancel in the mix while individually exceeding full scale.
    peak = max(
        float(np.max(np.abs(block))) for p, c in pairs for block in _render(p, c, shape)
    )
    trim = 10 ** (data["output_trim_db"] / 20)
    if not math.isfinite(peak) or peak <= 0:
        raise ValueError("Invalid stem peak")
    pad = min(1.0, 0.98 / (peak * trim))
    root = Path(tempfile.mkdtemp(prefix="LGMS-Stems-", dir=base))
    total = np.zeros((frames, channels), dtype=np.int64)
    tracks = []
    for i, (p, c) in enumerate(pairs, 1):
        dst = root / f"Track-{i:02d}.wav"
        pcm_sha = _print_track(dst, shape, _render(p, c, shape), trim * pad)
        sha_file = digest(dst)
        _readback(dst, shape, pcm_sha, total)
        tracks.append(
            {
                "track": i,
                "file": dst.name,
                "source": p.name,
                "sha256": sha_file,
                "muted": c["mute"],
            }
        )
    mix = media(verified["mix"])
    reference = root / REFERENCE
    reference.parent.mkdir(mode=0o700)
    with mix.open("rb") as source, reference.open("xb") as dest:
        shutil.copyfileobj(source, dest)
    residual, tolerance = _compare(
        reference, shape, total, len(paths), pad, verified["maximum_sample_error"]
    )
    if digest(reference) != data["mix_sha256"]:
        raise ValueError("Export reference changed")
    _load(file, sha)
    if digest(mix) != data["mix_sha256"] or any(
        digest(media(root / t["file"])) != t["sha256"] for t in tracks
    ):
        raise ValueError("Audio changed during stem export")
    result = {
        "format": "LGMS-Printed-2",
        "reference": REFERENCE,
        "session_replay_error": verified["maximum_sample_error"],
        "production_sha256": manifest_hash,
        "session_sha256": sha,
        "mix_sha256": data["mix_sha256"],
        "rate": rate,
        "frames": frames,
        "channels": channels,
        "pcm_bits": 24,
        "tracks": tracks,
        "restore_bus_gain_db": -20 * math.log10(pad) if pad < 1 else 0.0,
        "maximum_sample_error": residual,
        "tolerance": tolerance,
        "release_approved": False,
    }
    manifest = root / "Stems.json"
    with manifest.open("x") as stream:
        json.dump(result, stream, indent=2, allow_nan=False)
    return {
        **result,
        "folder": str(root),
        "manifest_sha256": digest(manifest),
        "external_hash_checked": bool(expected_sha256),
    }


def _number(value, limit):
    if type(value) not in (float, int) or not 0 <= value <= limit:
        raise ValueError("Invalid stem export measurement")
    return value


def verify_exported_stems(folder: str, expected_sha256: str = "") -> dict:
    """Check a printed stem folder locally. Pin Stems.json with its saved manifest_sha256. Re-sum version 2 prints against the bundled pre-master mix. Version 1 has file checks only. No writes or release approval."""
    from delivery_inventory import _file

    root = media(folder)
    manifest = _file(root, "Stems.json")
    if manifest.stat().st_size > 65536:
        raise ValueError("Oversized stem export manifest")
    raw = manifest.read_bytes()
    sha = hashlib.sha256(raw).hexdigest()
    if expected_sha256 and sha != expected_sha256:
        raise ValueError("Stem manifest checksum mismatch")
    data = json.loads(raw)
    version = data["format"]
    tracks = data["tracks"]
    shape = data["rate"], data["frames"], data["channels"]
    rate, frames, channels = shape
    if (
        version not in ("LGMS-Printed-1", "LGMS-Printed-2")
        or data["release_approved"] is not False
        or data["pcm_bits"] != 24
        or not isinstance(tracks, list)
        or not 2 <= len(tracks) <= 16
        or any(type(v) is not int for v in shape)
        or not 16000 <= rate <= 192000
        or channels not in (1, 2)
        or frames < rate
        or frames * channels > 32000000
    ):
        raise ValueError("Invalid stem export metadata")
    names = [f"Track-{i:02d}.wav" for i in range(1, len(tracks) + 1)]
    if {p.name for p in root.iterdir() if p.suffix.lower() == ".wav"} != set(names):
        raise ValueError("Unexpected or missing stem WAVs")
    files = {"Stems.json": sha}
    gain = _number(data["restore_bus_gain_db"], 25)
    total = np.zeros((frames, channels), dtype=np.int64)
    for i, (name, track) in enumerate(zip(names, tracks, strict=True), 1):
        if (
            track["file"] != name
            or type(track["track"]) is not int
            or track["track"] != i
            or type(track["muted"]) is not bool
        ):
            raise ValueError("Unexpected stem track entry")
        path = _file(root, name)
        if digest(path) != track["sha256"]:
            raise ValueError("Stem checksum mismatch: " + name)
        files[name] = track["sha256"]
        _readback(path, shape, None, total, track["muted"])
    replay = version == "LGMS-Printed-2"
    if not replay and (
        "reference" in data
        or "session_replay_error" in data
        or (root / "Reference").exists()
    ):
        raise ValueError("Conflicting stem export versions")
    residual = tolerance = None
    if replay:
        reference = _file(root, REFERENCE)
        if data["reference"] != REFERENCE or digest(reference) != data["mix_sha256"]:
            raise ValueError("Stem reference changed")
        files[REFERENCE] = data["mix_sha256"]
        residual, tolerance = _compare(
            reference,
            shape,
            total,
            len(tracks),
            10 ** (-gain / 20),
            _number(data["session_replay_error"], 2e-7),
        )
        if any(
            not math.isclose(actual, _number(data[key], 1), abs_tol=1e-12, rel_tol=0)
            for actual, key in [
                (residual, "maximum_sample_error"),
                (tolerance, "tolerance"),
            ]
        ):
            raise ValueError("Stem comparison measurements changed")
    if any(digest(_file(root, name)) != value for name, value in files.items()):
        raise ValueError("Stem export changed during verification")
    return {
        "manifest_sha256": sha,
        "external_hash_checked": bool(expected_sha256),
        "verified_tracks": len(tracks),
        "sum_checked": replay,
        "reference": REFERENCE if replay else None,
        "restore_bus_gain_db": gain,
        "maximum_sample_error": residual,
        "tolerance": tolerance,
        "release_approved": False,
    }
