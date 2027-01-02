"""Compare controlled stem contributions before common output trim."""

from pathlib import Path

import numpy as np
from scipy.fft import rfft, rfftfreq

from stem_session import _blocks, _edits, _geometry, _load
from vocal_space import EDGES, LIMIT


def _bands(path, control, rate, n, size):
    window = np.hanning(size)[:, None]
    bins = np.searchsorted(rfftfreq(size, 1 / rate), EDGES)
    scale = 2 / (size * np.sum(window**2))
    frames = []
    for _, block in _blocks(path, control, rate, n, 2, size):
        if len(block) == size:
            power = abs(rfft(block * window, axis=0)) ** 2
            frames.append(np.add.reduceat(power, bins, axis=0)[:-1] * scale)
    return 10 * np.log10(np.maximum(frames, 1e-16))


def diagnose(session, sha, lead, backing):
    paths, controls, _, data = _load(session, sha)
    pair = [lead, backing]
    if lead == backing or any(
        type(i) is not int or not 1 <= i <= len(paths) for i in pair
    ):
        raise ValueError("Choose distinct one-based lead and backing tracks")
    rate, n = data["rate"], data["frames"]
    settings = _edits(controls, [], rate, n)
    result = {
        "status": "skipped",
        "tracks": pair,
        "session_sha256": sha,
        "edits": [],
        "listening_required": True,
        "release_approved": False,
        "reason": "Insufficient sustained competition for a full-track trim",
    }
    size = round(rate / 4)
    levels = []
    for i in pair:
        path, control = paths[i - 1], settings[i - 1]
        if control["mute"]:
            return dict(result, reason="Selected track muted")
        if _geometry(path)[:2] != (rate, n):
            raise ValueError("Stem geometry changed")
        levels.append(_bands(path, control, rate, n, size))
    voice, bed = levels
    # Compare on the same side and in the same band. For tied lead levels
    # require competition even on the less crowded side.
    peak = voice.max(axis=(1, 2))
    gap = np.where(voice == peak[:, None, None], bed - voice, np.inf).min(axis=(1, 2))
    hit = (peak > -52) & (gap >= 3)
    spans = np.flatnonzero(np.diff(np.r_[False, hit, False].astype(int))).reshape(-1, 2)
    spans = [(int(a), int(b)) for a, b in spans if b - a >= 2]
    count = sum(b - a for a, b in spans)
    result.update(
        windows=len(hit),
        competing_windows=count,
        first_intervals_s=[
            [round(a * size / rate, 4), round(b * size / rate, 4)]
            for a, b in spans[:12]
        ],
    )
    if count < 4 or count * size < 0.6 * n:
        return result
    median = float(np.median(np.concatenate([gap[a:b] for a, b in spans])))
    gain = settings[backing - 1]["gain_db"]
    trim = min(LIMIT, round(0.4 * median, 2), gain + 90)
    if trim < 0.5:
        return result
    return dict(
        result,
        status="suggested",
        reason="Backing dominates the lead's strongest presence band",
        median_gap_db=round(median, 3),
        edits=[{"track": backing, "gain_db": gain - trim}],
    )


def confirm(advice, version):
    after = diagnose(
        Path(version["session"]), version["session_sha256"], *advice["tracks"]
    )
    if after["competing_windows"] > advice["competing_windows"] or (
        after["competing_windows"] == advice["competing_windows"]
        and after.get("median_gap_db", np.inf) >= advice["median_gap_db"]
    ):
        raise ValueError("No verified reduction in band competition")
    return dict(
        advice,
        status="trial",
        trial_competing_windows=after["competing_windows"],
        trial_median_gap_db=after.get("median_gap_db"),
    )
