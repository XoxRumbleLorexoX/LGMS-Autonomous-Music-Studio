"""Conservative, optional subtraction of stationary 50/60 Hz sinusoidal components."""

import json
import shutil
import tempfile
from pathlib import Path

import numpy as np
from scipy.fft import rfft

from bounce import digest, inspect_audio
from diagnosis import diagnose
from engineering import db, pcm
from input_copies import snapshot_inputs, verify_inputs
from pitch_preview import integer_audio, publish_alternative
from projects import media
from reference_pair import geometry


def candidates(diagnosis):
    tracks = {}
    for item in diagnosis["findings"]:
        if item["issue"] == "steady_tone":
            role = "vocal" if item["track"] == "lead" else "source"
            tracks.setdefault(role, set()).add(item["evidence"]["hz"])
    return {role: sorted(frequencies) for role, frequencies in tracks.items()}


def _lines(x, window):
    return rfft(x * window)[:70] * (2 / window.sum())


def _fit(x, rate, hz, window):
    count = len(x) // rate
    if count < 4:
        return None
    values = []
    for i in range(count):
        block = x[i * rate : (i + 1) * rate]
        line = _lines(block, window)
        v = line[hz]
        neighbours = np.r_[line[hz - 7 : hz - 2], line[hz + 3 : hz + 8]]
        # Only a quiet, isolated component of a substantially stronger programme.
        if (
            not -65 < db(abs(v)) <= -25
            or abs(v) < 10 * max(abs(neighbours))
            or abs(v) > 0.25 * np.sqrt(np.mean(block.astype(float) ** 2))
            or (b"\x01" * 32 in (block == 0).tobytes())
        ):
            return None
        values.append(v)
    centre = complex(np.mean(values))
    if not abs(centre) > 0 or max(abs(np.asarray(values) - centre)) > 0.12 * abs(
        centre
    ):
        return None
    return centre


def _reduce(x, out, rate, frequencies, checkpoint):
    edits = []
    window = np.hanning(rate)
    count = len(x) // rate
    taper = np.linspace(0, 1, rate // 20)
    for ch in range(x.shape[1]):
        for hz in frequencies:
            checkpoint("hum_fit")
            centre = _fit(x[:, ch], rate, hz, window)
            if centre is None:
                continue
            tone = (
                np.real(centre * np.exp(2j * np.pi * hz * np.arange(rate) / rate))
                * 0.80
            )
            for i in range(count):
                span = slice(i * rate, (i + 1) * rate)
                correction = tone.copy()
                if i == 0:
                    correction[: len(taper)] *= taper
                if i == count - 1:
                    correction[-len(taper) :] *= taper[::-1]
                samples = out[span, ch].astype(np.int64) - np.rint(
                    correction * 2**31
                ).astype(np.int64)
                if np.any(abs(samples) >= 2**31):
                    return []
                out[span, ch] = samples
            edits.append(
                {
                    "channel": ch + 1,
                    "hz": hz,
                    "start_frame": 0,
                    "end_frame": count * rate,
                }
            )
    for edit in edits:
        ch = edit["channel"] - 1
        hz = edit["hz"]
        reductions = []
        for i in range(count):
            span = slice(i * rate, (i + 1) * rate)
            before = abs(_lines(x[span, ch], window)[hz])
            after = abs(_lines(out[span, ch] / 2**31, window)[hz])
            reductions.append(db(before) - db(after))
        if min(reductions) < 9:
            return []
        edit["minimum_reduction_db"] = round(min(reductions), 2)
    return edits


def render_hum(folder, role, frequencies, checkpoint):
    source = folder / "Inputs" / (role + ".wav")
    evidence = {
        "status": "unchanged",
        "source_sha256": digest(source),
        "frequencies": frequencies,
        "applied_to_mix": False,
        "listening_required": True,
        "edits": [],
    }
    info = geometry(source)
    if shutil.disk_usage(folder).free < info["channels"] * info["frames"] * 24:
        return {**evidence, "reason": "Insufficient space for previews"}
    rate, x = pcm(source)
    out = integer_audio(source)
    edits = _reduce(x, out, rate, frequencies, checkpoint)
    if not edits:
        return {
            **evidence,
            "reason": "No quiet component passed stability and reduction checks",
        }
    evidence["edits"] = edits
    del x
    return publish_alternative(
        folder, "Hum-" + role, source, rate, out, evidence, checkpoint
    )


def verify_hum(folder, hashes, requested, decisions):
    if set(decisions) != set(requested):
        raise ValueError("Missing or unexpected hum decision")
    for role, frequencies in requested.items():
        if role not in ("vocal", "source") or not set(frequencies) <= {50, 60}:
            raise ValueError("Invalid hum source")
        item = decisions[role]
        source = folder / "Inputs" / (role + ".wav")
        root = folder / ("Hum-" + role)
        if (
            item["source_sha256"] != hashes[role]
            or item["frequencies"] != frequencies
            or item["applied_to_mix"] is not False
            or item["listening_required"] is not True
        ):
            raise ValueError("Invalid hum evidence")
        if item["status"] == "unchanged":
            if (
                root.exists()
                or root.is_symlink()
                or item["edits"]
                or not item["reason"]
            ):
                raise ValueError("Invalid hum bypass")
            continue
        spec = geometry(source)
        rate = spec["rate"]
        if item["status"] != "preview" or not item["edits"] or item["rate"] != rate:
            raise ValueError("Invalid hum preview")
        for edit in item["edits"]:
            if (
                edit["hz"] not in frequencies
                or not 1 <= edit["channel"] <= spec["channels"]
                or edit["start_frame"] != 0
                or edit["end_frame"] != spec["frames"] // rate * rate
                or not edit["minimum_reduction_db"] >= 9
            ):
                raise ValueError("Invalid hum reduction")
        a, b = item["levels"]
        pair = item["previews"]
        if (
            not b["dbtp"] <= -1
            or not abs(a["lufs"] - b["lufs"]) <= 0.5
            or not abs(pair["A"]["lufs"] - pair["B"]["lufs"]) <= 0.2
        ):
            raise ValueError("Unsafe hum preview levels")
        for label, sha in (
            ("A", pair["A"]["sha256"]),
            ("B", pair["B"]["sha256"]),
            ("Alternative", item["alternative_sha256"]),
        ):
            p = root / (label + ".wav")
            if (
                p.resolve() != p
                or not p.is_file()
                or digest(p) != sha
                or geometry(p) != spec
            ):
                raise ValueError("Hum preview changed")


def hum_preview(source: str) -> dict:
    """Audition quiet stable 50/60 Hz reduction on a local PCM WAV copy. A musical note can resemble hum. Never applies edits to the mix."""
    src = media(source)
    info = inspect_audio(src)
    if (
        info["format"] != "wav"
        or info["rate"] < 16000
        or info["channels"] * info["frames"] > 32000000
    ):
        raise ValueError(
            "Use 16 kHz or higher PCM WAV up to 32 million channel samples"
        )
    hashes = {"source": digest(src)}
    folder = Path(tempfile.mkdtemp(prefix="LGMS-Hum-", dir=src.parent))
    copies = snapshot_inputs(folder, {"source": src}, hashes)
    rate, x = pcm(copies["source"])
    requested = candidates(diagnose(x, rate))
    del x
    decisions = {
        role: render_hum(folder, role, hz, lambda stage: None)
        for role, hz in requested.items()
    }
    verify_inputs(folder / "Inputs", hashes)
    verify_hum(folder, hashes, requested, decisions)
    if digest(src) != hashes["source"]:
        raise ValueError("Original changed during hum preview")
    result = decisions.get(
        "source",
        {
            "status": "unchanged",
            "reason": "No persistent 50/60 Hz candidate",
            "source_sha256": hashes["source"],
            "applied_to_mix": False,
        },
    )
    with (folder / "Hum.json").open("x") as f:
        json.dump(result, f, indent=2, allow_nan=False)
    return {"folder": str(folder), **result}
