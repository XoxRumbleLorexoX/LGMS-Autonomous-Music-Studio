"""Portable LGMS PCM stem sessions. Each render is a new, independent version."""

import json
import math
import shutil
import tempfile
import wave
from pathlib import Path

import numpy as np
from scipy.io import wavfile

from bounce import digest
from engineering import pcm
from projects import media

DEFAULTS = {"gain_db": 0.0, "balance": 0.0, "mute": False, "automation": []}
NAME = "MixSession.json"
PROCESSED = ["Backing.wav", "Lead.wav"]


def _geometry(path):
    if path.suffix.lower() != ".wav" or not path.is_file():
        raise ValueError("Choose standalone PCM WAV stems")
    with wave.open(str(path)) as f:
        rate, n, c = f.getframerate(), f.getnframes(), f.getnchannels()
        if (
            c not in (1, 2)
            or not 16000 <= rate <= 192000
            or n < rate
            or n * c > 32000000
        ):
            raise ValueError(
                "Use mono/stereo 16–192 kHz stems, at least 1 s, at most 32 million channel samples"
            )
        f.setpos(n - 1)
        if len(f.readframes(1)) != c * f.getsampwidth():
            raise ValueError("Truncated stem")
        return rate, n, c


def _number(value, low, high):
    if type(value) not in (float, int) or not low <= value <= high:
        raise ValueError(f"Expected a number from {low} to {high}")
    return float(value)


def _controls(value, rate, frames):
    if (
        not isinstance(value, dict)
        or set(value) != set(DEFAULTS)
        or type(value["mute"]) is not bool
    ):
        raise ValueError("Invalid stem controls")
    curve = value["automation"]
    if not isinstance(curve, list) or len(curve) > 512:
        raise ValueError("Use at most 512 automation points per stem")
    points = []
    last = -1
    for p in curve:
        if not isinstance(p, list) or len(p) != 2:
            raise ValueError("Use [seconds, dB] automation points")
        t = _number(p[0], 0, frames / rate)
        position = round(t * rate)
        if position <= last:
            raise ValueError("Automation times must increase by at least one frame")
        last = position
        points.append([t, _number(p[1], -90, 12)])
    return {
        "gain_db": _number(value["gain_db"], -90, 12),
        "balance": _number(value["balance"], -1, 1),
        "mute": value["mute"],
        "automation": points,
    }


def _edits(tracks, edits, rate, n):
    seen = set()
    for edit in edits:
        if not isinstance(edit, dict) or len(edit) < 2:
            raise ValueError("Specify a track and controls")
        i = edit.get("track")
        if type(i) is not int or not 1 <= i <= len(tracks) or i in seen:
            raise ValueError("Use unique one-based track numbers")
        seen.add(i)
        tracks[i - 1].update({k: v for k, v in edit.items() if k != "track"})
    settings = [_controls(v, rate, n) for v in tracks]
    if all(v["mute"] for v in settings):
        raise ValueError("All tracks are muted")
    return settings


def _save(root, names, hashes, settings, rate, n, mix, trim, parent=None):
    data = {
        "format": "LGMS-PCM-1",
        "rate": rate,
        "frames": n,
        "parent_session_sha256": parent,
        "tracks": [
            {"file": name, "sha256": sha, "controls": control}
            for name, sha, control in zip(names, hashes, settings, strict=True)
        ],
        "mix": mix.name,
        "mix_sha256": digest(mix),
        "output_trim_db": 20 * math.log10(trim),
        "release_approved": False,
    }
    with (root / NAME).open("x", encoding="utf-8") as f:
        json.dump(data, f, indent=2, allow_nan=False)
    return digest(root / NAME)


def production_session(folder):
    """Describe the approved file layout, even if a different mix was retained."""
    paths = [folder / name for name in PROCESSED]
    rate, n, _ = _geometry(paths[0])
    if _geometry(paths[1])[:2] != (rate, n):
        raise ValueError("Unaligned production stems")
    return _save(
        folder,
        PROCESSED,
        [digest(p) for p in paths],
        [DEFAULTS, DEFAULTS],
        rate,
        n,
        folder / "VocalMix.wav",
        1,
    )


def _names(count):
    return [f"Stem-{i + 1:02d}.wav" for i in range(count)]


def _load(path, expected):
    if path.name != NAME or path.stat().st_size > 2000000:
        raise ValueError("Choose MixSession.json")
    sha = digest(path)
    if expected and expected != sha:
        raise ValueError("Session checksum mismatch")
    data = json.loads(path.read_text(encoding="utf-8"))
    tracks = data["tracks"]
    if data["format"] != "LGMS-PCM-1" or not 2 <= len(tracks) <= 16:
        raise ValueError("Invalid LGMS stem session")
    names = [t["file"] for t in tracks]
    if names != PROCESSED and names != _names(len(tracks)):
        raise ValueError("Unexpected session media names")
    paths = [media(path.parent / name) for name in names]
    if (
        any(
            p.parent != path.parent
            or p.stat().st_nlink != 1
            or digest(p) != t["sha256"]
            for p, t in zip(paths, tracks, strict=True)
        )
        or digest(path) != sha
    ):
        raise ValueError("Session media changed")
    return paths, [t["controls"] for t in tracks], sha, data


def _blocks(path, control, rate, n, channels, block_size=65536):
    sr, x = pcm(path)
    if sr != rate or len(x) != n:
        raise ValueError("Stem geometry changed")
    pan = control["balance"]
    sides = np.array([1 - max(pan, 0), 1 + min(pan, 0)])[:channels]
    points = control["automation"]
    times = [round(t * rate) for t, _ in points]
    gains = [g for _, g in points]
    for start in range(0, n, block_size):
        end = min(n, start + block_size)
        db = control["gain_db"]
        if points:
            db = db + np.interp(np.arange(start, end), times, gains)[:, None]
        yield start, x[start:end] * sides * 10 ** (db / 20)


def _sum(paths, settings, rate, n, channels):
    mix = np.zeros((n, channels), dtype=np.float64)
    for path, control in zip(paths, settings, strict=True):
        if control["mute"]:
            continue
        for start, samples in _blocks(path, control, rate, n, channels):
            mix[start : start + len(samples)] += samples
    peak = float(np.max(np.abs(mix)))
    if peak < 1e-6 or not math.isfinite(peak):
        raise ValueError("Mix is silent or cancelled")
    trim = min(1.0, 0.98 / peak)
    mix *= trim
    return np.rint(mix * 2**31).astype(np.int32), trim


def mix_stems(
    sources: list[str] | None = None,
    session: str = "",
    edits: list[dict] | None = None,
    expected_sha256: str = "",
) -> dict:
    """Mix 2–16 aligned local PCM WAV sources in order or reopen MixSession.json. Optional edits use one-based track, gain_db (-90 to 12), balance (-1 left to 1 right), mute and automation [[seconds, additive dB], ...]. Each call creates a new version. Supply expected_sha256 to pin a session. No mastering or DAW edits."""
    if bool(sources) == bool(session) or (expected_sha256 and not session):
        raise ValueError("Supply either sources or a saved session")
    parent = None
    if session:
        file = media(session)
        paths, controls, parent, data = _load(file, expected_sha256)
    else:
        if not 2 <= len(sources) <= 16:
            raise ValueError("Choose 2–16 stems")
        paths = [media(s) for s in sources]
        controls = [DEFAULTS.copy() for _ in paths]
    if len({(p.stat().st_dev, p.stat().st_ino) for p in paths}) != len(paths):
        raise ValueError("Choose distinct stems")
    shapes = [_geometry(p) for p in paths]
    rate, n, _ = shapes[0]
    if any(s[:2] != (rate, n) for s in shapes):
        raise ValueError("Align sample rates and frame counts")
    if session and (data["rate"], data["frames"]) != (rate, n):
        raise ValueError("Session geometry changed")
    settings = _edits(controls, edits or [], rate, n)
    c = 2 if any(t["balance"] for t in settings) else max(s[2] for s in shapes)
    if n * c > 32000000:
        raise ValueError("Output exceeds 32 million channel samples")
    hashes = [digest(p) for p in paths]
    if session and hashes != [t["sha256"] for t in data["tracks"]]:
        raise ValueError("Session media changed")
    base = media(".")
    if (
        shutil.disk_usage(base).free
        < sum(p.stat().st_size for p in paths) + n * c * 4 + 2000000
    ):
        raise ValueError("Insufficient space for a new stem session")
    root = Path(tempfile.mkdtemp(prefix="LGMS-Mix-", dir=base))
    names = _names(len(paths))
    copies = [root / name for name in names]
    for src, dst, sha in zip(paths, copies, hashes, strict=True):
        with src.open("rb") as inp, dst.open("xb") as out:
            shutil.copyfileobj(inp, out)
        if digest(dst) != sha:
            raise ValueError("Stem changed during backup")
    samples, trim = _sum(copies, settings, rate, n, c)
    mix = root / "Mix.wav"
    with mix.open("xb") as out:
        wavfile.write(out, rate, samples)
    sr, actual = wavfile.read(mix, mmap=True)
    if sr != rate or not np.array_equal(actual.reshape(n, c), samples):
        raise ValueError("Mix readback failed")
    if (
        hashes != [digest(p) for p in paths]
        or hashes != [digest(p) for p in copies]
        or (session and digest(file) != parent)
    ):
        raise ValueError("Stem inputs changed during rendering")
    sha = _save(root, names, hashes, settings, rate, n, mix, trim, parent)
    return {
        "session": str(root / NAME),
        "session_sha256": sha,
        "mix": str(mix),
        "mix_sha256": digest(mix),
        "tracks": len(paths),
        "rate": rate,
        "frames": n,
        "channels": c,
        "output_trim_db": 20 * math.log10(trim),
        "parent_session_sha256": parent,
        "release_approved": False,
        "listening_required": True,
    }


def verify_production_session(data, files):
    """Match a delivered session against already verified media, even after relocation."""
    mix = files["VocalMix.wav"]
    expected = {
        "format": "LGMS-PCM-1",
        "rate": mix["rate"],
        "frames": mix["frames"],
        "parent_session_sha256": None,
        "tracks": [
            {"file": name, "sha256": files[name]["sha256"], "controls": DEFAULTS}
            for name in PROCESSED
        ],
        "mix": "VocalMix.wav",
        "mix_sha256": mix["sha256"],
        "output_trim_db": 0.0,
        "release_approved": False,
    }
    if data != expected:
        raise ValueError("Stem session does not match the delivered mix")


def verify_stem_session(session: str, expected_sha256: str = "") -> dict:
    """Rebuild a saved LGMS stem mix in memory and check all PCM samples, settings and checksums. No file changes."""
    path = media(session)
    paths, controls, sha, data = _load(path, expected_sha256)
    production = [p.name for p in paths] == PROCESSED
    name = "VocalMix.wav" if production else "Mix.wav"
    if data["mix"] != name or data["release_approved"] is not False:
        raise ValueError("Unexpected session output")
    mix = media(path.parent / name)
    if mix.stat().st_nlink != 1 or digest(mix) != data["mix_sha256"]:
        raise ValueError("Rendered mix changed")
    rate, n, channels = _geometry(mix)
    shapes = [_geometry(p) for p in paths]
    if (rate, n) != (data["rate"], data["frames"]) or any(
        s[:2] != (rate, n) for s in shapes
    ):
        raise ValueError("Session geometry changed")
    settings = _edits(controls, [], rate, n)
    if production and settings != [DEFAULTS, DEFAULTS]:
        raise ValueError("Expected unity production stems")
    if channels != (
        2 if any(t["balance"] for t in settings) else max(s[2] for s in shapes)
    ):
        raise ValueError("Session channel count changed")
    samples, trim = _sum(paths, settings, rate, n, channels)
    if not math.isclose(data["output_trim_db"], 20 * math.log10(trim), abs_tol=1e-9):
        raise ValueError("Session trim changed")
    _, actual = wavfile.read(mix, mmap=True)
    if actual.dtype != np.int32:
        raise ValueError("Expected a 32-bit PCM mix")
    actual = actual.reshape(n, channels)
    error = 0.0
    for start in range(0, n, 65536):
        segment = slice(start, start + 65536)
        error = max(
            error,
            float(np.max(abs(actual[segment].astype(np.int64) - samples[segment])))
            / 2**31,
        )
    if error > (2e-7 if production else 0):
        raise ValueError("Stem replay does not reproduce the mix")
    if (
        digest(path) != sha
        or digest(mix) != data["mix_sha256"]
        or any(
            digest(p) != t["sha256"] for p, t in zip(paths, data["tracks"], strict=True)
        )
    ):
        raise ValueError("Session changed during verification")
    return {
        "verified": True,
        "session_sha256": sha,
        "external_hash_checked": bool(expected_sha256),
        "mix": str(mix),
        "maximum_sample_error": error,
        "tracks": len(paths),
        "frames": n,
        "rate": rate,
        "channels": channels,
        "release_approved": False,
    }


def pin_bundle(session, expected=""):
    """Freeze only the recognised media layout. Never trust arbitrary JSON paths."""
    path = media(session)
    paths, _, sha, data = _load(path, expected)
    names = [p.name for p in paths]
    name = "VocalMix.wav" if names == PROCESSED else "Mix.wav"
    mix = media(path.parent / name)
    if (
        data["mix"] != name
        or mix.stat().st_nlink != 1
        or digest(mix) != data["mix_sha256"]
    ):
        raise ValueError("Rendered mix changed")
    return mix, {
        "session_sha256": sha,
        "mix": name,
        "mix_sha256": data["mix_sha256"],
        "tracks": {
            p.name: t["sha256"] for p, t in zip(paths, data["tracks"], strict=True)
        },
    }


def bundle_files(bundle, source_hash):
    tracks = bundle["tracks"]
    names = sorted(tracks)
    if not 2 <= len(names) <= 16 or names not in (PROCESSED, _names(len(names))):
        raise ValueError("Unexpected editable stem list")
    mix = "VocalMix.wav" if names == PROCESSED else "Mix.wav"
    if bundle["mix"] != mix or bundle["mix_sha256"] != source_hash:
        raise ValueError("Editable session and production input disagree")
    return {
        "Editable/" + name: sha
        for name, sha in {
            **tracks,
            mix: source_hash,
            NAME: bundle["session_sha256"],
        }.items()
    }


def copy_bundle(folder, source, bundle, source_hash, checkpoint):
    files = bundle_files(bundle, source_hash)
    origin = source.parent
    if shutil.disk_usage(folder).free < sum(
        (origin / Path(name).name).stat().st_size for name in files
    ):
        raise ValueError("Insufficient space for editable session")
    (folder / "Editable").mkdir(mode=0o700)
    for name, sha in files.items():
        checkpoint("copy_stem_session")
        src = media(origin / Path(name).name)
        dst = folder / name
        if src.parent != origin or src.stat().st_nlink != 1 or not src.is_file():
            raise ValueError("Invalid session media")
        with src.open("rb") as inp, dst.open("xb") as out:
            shutil.copyfileobj(inp, out)
        if digest(dst) != sha:
            raise ValueError("Session changed while copying")
    checkpoint("replay_stem_session")
    verify_bundle(folder, bundle)


def verify_bundle(folder, bundle):
    path = folder / "Editable" / NAME
    _, actual = pin_bundle(path, bundle["session_sha256"])
    if actual != bundle:
        raise ValueError("Editable session inventory changed")
    return verify_stem_session(str(path), bundle["session_sha256"])


def verify_revision_controls(previous, trial, origin):
    """Reapply only the recorded control edits without opening external media."""
    expected = _edits(
        [dict(t["controls"]) for t in previous["tracks"]],
        origin["edits"],
        previous["rate"],
        previous["frames"],
    )
    if (
        trial["parent_session_sha256"] != origin["parent_session_sha256"]
        or [t["sha256"] for t in previous["tracks"]]
        != [t["sha256"] for t in trial["tracks"]]
        or expected != [t["controls"] for t in trial["tracks"]]
    ):
        raise ValueError("Stem revision does not match the saved control edits")


def save_dry_bundle(root, backing, lead):
    """Preserve the unprocessed balance alongside a held vocal production."""
    target = root / "Editable"
    target.mkdir(mode=0o700)
    paths = []
    for source, name in zip((backing, lead), _names(2), strict=True):
        path = target / name
        with source.open("rb") as src, path.open("xb") as dst:
            shutil.copyfileobj(src, dst)
        paths.append(path)
    rate, n, channels = _geometry(root / "Dry.wav")
    settings = [DEFAULTS, DEFAULTS]
    samples, trim = _sum(paths, settings, rate, n, channels)
    mix = target / "Mix.wav"
    with mix.open("xb") as out:
        wavfile.write(out, rate, samples)
    sha = _save(
        target,
        _names(2),
        [digest(path) for path in paths],
        settings,
        rate,
        n,
        mix,
        trim,
    )
    return pin_bundle(target / NAME, sha)[1]


def verify_dry_bundle(root, bundle):
    """Allow the rounding of a float dry sum converted to 24-bit PCM."""
    verify_bundle(root, bundle)
    rate, dry = pcm(root / "Dry.wav")
    sr, rebuilt = pcm(root / "Editable" / "Mix.wav")
    if rate != sr or dry.shape != rebuilt.shape:
        raise ValueError("Dry stem geometry changed")
    error = max(
        float(np.max(np.abs(dry[i : i + 65536] - rebuilt[i : i + 65536])))
        for i in range(0, len(dry), 65536)
    )
    if error > 4e-7:
        raise ValueError("Dry stem balance changed")
    return error
