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


def _section_curve(existing, spans, gap, size, rate, limit=LIMIT):
    """Add dB envelopes on the same sample grid used by the stem mixer."""
    ramp = round(0.05 * rate)
    points = {}
    sections = []
    for a, b in spans:
        start, end = a * size, b * size
        before = float(np.median(gap[a:b]))
        depth = min(limit, round(0.4 * before, 2))
        points.update({start: 0, start + ramp: -depth, end - ramp: -depth, end: 0})
        sections.append(
            {
                "start_s": start / rate,
                "end_s": end / rate,
                "cut_db": depth,
                "before_db": round(before, 3),
                "windows": [a, b],
            }
        )
    original = {round(t * rate): g for t, g in existing} or {0: 0}
    grid = sorted(points.keys() | original.keys())
    if len(grid) > 512:
        return [], "Combined automation would exceed 512 points"
    curve = np.interp(grid, list(original), list(original.values())) + np.interp(
        grid, list(points), list(points.values())
    )
    if np.min(curve) < -90:
        return [], "Combined automation would fall below -90 dB"
    return [
        [frame / rate, float(value)] for frame, value in zip(grid, curve, strict=True)
    ], sections


def diagnose(
    session, sha, lead, backing, section_automation=False, *, verify_sections=None
):
    return _diagnose(
        _load(session, sha), {}, sha, lead, backing, section_automation, verify_sections
    )


def strongest_overlap(session, sha, tracks, checkpoint, policy=None):
    """Rank by proposed depth times duration. Preserve input order on ties."""
    limit = policy["maximum_cut_db"] if policy else LIMIT
    if limit not in (LIMIT / 2, LIMIT):
        raise ValueError("Invalid balance limit")
    loaded = _load(session, sha)
    lead_cache = {}
    ranked = []
    for backing in tracks[1:]:
        checkpoint()
        advice = _diagnose(
            loaded, lead_cache, sha, tracks[0], backing, True, None, limit
        )
        score = round(
            sum(
                (s["end_s"] - s["start_s"]) * s["cut_db"]
                for s in advice.get("sections", [])
            ),
            6,
        )
        ranked.append((score, advice))
    ranked.sort(key=lambda row: row[0], reverse=True)
    best = ranked[0][1]
    if policy:
        best["maximum_cut_db"] = limit
    if len(ranked) > 1:
        best["ranking"] = [
            {
                "backing": item["tracks"][1],
                "db_seconds": score,
                "reason": item["reason"],
            }
            for score, item in ranked
        ]
        if not best["edits"]:
            best["reason"] = "No eligible section edits among remaining tracks"
    return best


def _diagnose(
    loaded, cache, sha, lead, backing, section_automation, verify_sections, limit=LIMIT
):
    paths, controls, _, data = loaded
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
        if i == lead and i not in cache:
            cache[i] = _bands(path, control, rate, n, size)
        levels.append(cache[i] if i == lead else _bands(path, control, rate, n, size))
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
    if verify_sections:
        checks = []
        for section in verify_sections:
            a, b = section["windows"]
            if not 0 <= a < b <= len(gap):
                raise ValueError("Trial duration changed")
            after = round(float(np.median(gap[a:b])), 3)
            if after >= section["before_db"]:
                raise ValueError("No verified reduction in a targeted section")
            checks.append(dict(section, after_db=after))
        return dict(result, sections=checks)
    if section_automation:
        result.update(
            section_automation=True,
            reason="No sustained competition for section automation",
        )
        if not spans:
            return result
        curve, sections = _section_curve(
            settings[backing - 1]["automation"], spans, gap, size, rate, limit
        )
        if not curve:
            return dict(result, reason=sections)
        return dict(
            result,
            status="suggested",
            sections=sections,
            reason="Lower backing only during sustained competition",
            edits=[{"track": backing, "automation": curve}],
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
        Path(version["session"]),
        version["session_sha256"],
        *advice["tracks"],
        verify_sections=advice.get("sections"),
    )
    if advice.get("sections"):
        if (
            not after.get("sections")
            or after["competing_windows"] > advice["competing_windows"]
        ):
            raise ValueError("Section trial could not be verified")
        return dict(
            advice,
            status="trial",
            sections=after["sections"],
            trial_competing_windows=after["competing_windows"],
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
