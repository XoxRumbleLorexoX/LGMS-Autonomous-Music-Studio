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


def _readback(path, shape, expected_pcm, total):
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
            check.update(raw)
            # Sign-extend little-endian 24-bit samples without rounding.
            packed = np.zeros((size * channels, 4), dtype="u1")
            packed[:, 1:] = np.frombuffer(raw, dtype="u1").reshape(-1, 3)
            total[start : start + size] += (
                packed.view("<i4").reshape(size, channels) >> 8
            )
    if check.hexdigest() != expected_pcm:
        raise ValueError("Stem samples changed during export")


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
    if shutil.disk_usage(base).free < frames * channels * 3 * len(paths) + 2000000:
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
    _, actual = wavfile.read(mix, mmap=True)
    actual = actual.reshape(frames, channels)
    residual = 0.0
    for start in range(0, frames, BLOCK):
        chunk = slice(start, start + BLOCK)
        error = total[chunk] / (UNIT * pad) - actual[chunk].astype(np.float64) / 2**31
        residual = max(residual, float(np.max(np.abs(error))))
    tolerance = (
        verified["maximum_sample_error"]
        + len(paths) / (2 * UNIT * pad)
        + 2**-32
        + 1e-12
    )
    if residual > tolerance:
        raise ValueError("Printed stems do not reproduce the session mix")
    _load(file, sha)
    if digest(mix) != data["mix_sha256"] or any(
        digest(media(root / t["file"])) != t["sha256"] for t in tracks
    ):
        raise ValueError("Audio changed during stem export")
    result = {
        "format": "LGMS-Printed-1",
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
