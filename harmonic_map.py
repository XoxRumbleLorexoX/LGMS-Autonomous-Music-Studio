"""Read-only tonal hypotheses from the original mix or isolated backing."""

from itertools import groupby

import numpy as np
from scipy.fft import rfft

from bounce import digest
from engineering import pcm
from projects import media
from vendor.svedki.analysis.gbanalyze import tonality

# Reuse the bundled MIT-licensed Krumhansl–Kessler templates.
PROFILES = [
    (f"{name} {mode}", np.roll(profile, root))
    for root, name in enumerate(tonality.TONICS)
    for mode, profile in (("major", tonality._MAJOR), ("minor", tonality._MINOR))
]
TRIADS = [
    (f"{name} {mode}", [root, (root + third) % 12, (root + 7) % 12])
    for root, name in enumerate(tonality.TONICS)
    for mode, third in (("major", 4), ("minor", 3))
]
TEMPLATES = np.stack([p - p.mean() for _, p in PROFILES])
TEMPLATES /= np.linalg.norm(TEMPLATES, axis=1, keepdims=True)


def _chroma(block, rate):
    """Combine channel powers before peak picking so polarity cannot erase pitches."""
    n = len(block)
    if n < rate / 4:
        return None
    power = np.mean(
        abs(rfft(block * np.hanning(n)[:, None], n=rate, axis=0)[75:2001]) ** 2, axis=1
    )
    if power.max() < (n * 0.0001) ** 2 or power.max() < 30 * np.mean(power):
        return None
    peaks = (
        np.flatnonzero(
            (power[1:-1] > power[:-2])
            & (power[1:-1] >= power[2:])
            & (power[1:-1] > power.max() * 0.01)
        )
        + 1
    )
    if not peaks.size:
        return None
    notes = 69 + 12 * np.log2((peaks + 75) / 440)
    keep = abs(notes - np.rint(notes)) <= 0.4
    classes = np.rint(notes[keep]).astype(int) % 12
    weights = np.bincount(classes, weights=np.sqrt(power[peaks[keep]]), minlength=12)
    return weights / weights.sum() if weights.sum() > 0 else None


def _triad(c):
    fits = sorted(
        (
            (float(c[indices].sum()), name)
            for name, indices in TRIADS
            if min(c[indices]) >= 0.11
        ),
        reverse=True,
    )
    if (
        not fits
        or fits[0][0] < 0.80
        or (len(fits) > 1 and fits[0][0] - fits[1][0] < 0.12)
    ):
        return None
    return fits[0][1]


def _key(c, seconds):
    result = {"key": None, "runner_up": None, "margin": None}
    if seconds < 4 or np.count_nonzero(c > 0.04) < 5:
        return {**result, "reason": "insufficient tonal evidence"}
    centred = c - c.mean()
    norm = np.linalg.norm(centred)
    if norm < 0.08:
        return {**result, "reason": "diffuse pitch classes"}
    scores = TEMPLATES @ (centred / norm)
    first, second = np.argsort(-scores, kind="stable")[:2]
    gap = float(scores[first] - scores[second])
    result.update(
        leading=PROFILES[first][0],
        runner_up=PROFILES[second][0],
        margin=round(gap, 4),
        score=round(float(scores[first]), 4),
    )
    if scores[first] < 0.65 or gap < 0.09:
        return {**result, "reason": "weak fit or competing keys"}
    result["key"] = result["leading"]
    return result


def analyse(x, rate, track, declared=""):
    if declared and tonality.parse_key(declared) is None:
        raise ValueError("Use a major or minor key such as C major or F# minor")
    sections = []
    chords = []
    total = np.zeros(12)
    duration = 0.0
    for start in range(0, len(x), 8 * rate):
        end = min(start + 8 * rate, len(x))
        profile = np.zeros(12)
        active = 0.0
        for offset in range(start, end, 2 * rate):
            stop = min(offset + 2 * rate, end)
            window = np.zeros(12)
            used = 0.0
            votes = []
            for i in range(offset, stop, rate // 2):
                frame = x[i : min(i + rate // 2, stop)]
                c = _chroma(frame, rate)
                if c is not None:
                    seconds = len(frame) / rate
                    window += c * seconds
                    used += seconds
                    votes.append(_triad(c))
            active += used
            profile += window
            label = _triad(window / used) if used >= 1 else None
            if (
                label
                and used * rate >= 0.75 * (stop - offset)
                and votes.count(label) >= 0.75 * len(votes)
            ):
                if (
                    chords
                    and chords[-1]["chord"] == label
                    and chords[-1]["end_frame"] == offset
                ):
                    chords[-1]["end_frame"] = stop
                else:
                    chords.append(
                        {"start_frame": offset, "end_frame": stop, "chord": label}
                    )
        total += profile
        duration += active
        estimate = _key(profile / max(active, 1), active)
        sections.append(
            {
                "start_frame": start,
                "end_frame": end,
                "active_s": round(active, 3),
                **estimate,
            }
        )
    for row in sections + chords:
        row["start_s"] = round(row["start_frame"] / rate, 4)
        row["end_s"] = round(row["end_frame"] / rate, 4)
    changes = []
    previous = None
    for label, group in groupby(sections, key=lambda row: row["key"]):
        run = list(group)
        if not label or len(run) < 2 or sum(s["active_s"] for s in run) < 12:
            continue
        if previous and previous != label:
            changes.append(
                {
                    "at_frame": run[0]["start_frame"],
                    "at_s": run[0]["start_s"],
                    "from": previous,
                    "to": label,
                }
            )
        previous = label
    overall = _key(total / max(duration, 1), duration)
    if changes or (previous and overall["key"] and overall["key"] != previous):
        overall.update(key=None, reason="conflicting tonal centres")
    return {
        "track": track,
        "frames": len(x),
        "rate": rate,
        "overall": overall,
        "sections": sections,
        "possible_changes": changes,
        "triads": chords,
        "declared": declared or None,
        "relation": tonality.key_relation(declared, overall["key"]),
        "listening_required": True,
    }


def harmonic_map(source: str, declared_key: str = "") -> dict:
    """Estimate major/minor keys and triads across a local PCM WAV. Optional declared_key checks agreement. Frame positions are zero-based. Never edits audio."""
    path = media(source)
    if path.suffix.lower() != ".wav":
        raise ValueError("Supply a PCM WAV")
    sha = digest(path)
    rate, x = pcm(path)
    if rate < 16000 or x.size > 32000000:
        raise ValueError("Use 16 kHz or higher up to 32 million channel samples")
    result = analyse(x, rate, "mix", declared_key)
    if digest(path) != sha:
        raise ValueError("Input changed during harmonic analysis")
    return {"source_sha256": sha, **result}


def verify_map(source, track, record):
    rate, x = pcm(source)
    if not isinstance(record, dict) or record != analyse(x, rate, track):
        raise ValueError("Harmonic map differs from verified input")


def report_html(record):
    from html import escape

    rate = record["rate"]

    def span(row):
        return f"{row['start_frame'] / rate:.2f}–{row['end_frame'] / rate:.2f} s"

    summary = record["overall"]
    headline = summary["key"] or "Uncertain · " + summary["reason"]
    parts = [
        "<h3>Harmonic map · " + escape(record["track"]) + "</h3>",
        "<p>"
        + escape(headline)
        + ". Check the estimates by ear. Margins are differences in profile correlation, not probabilities.</p>",
    ]
    for change in record["possible_changes"]:
        parts.append(
            f"<p>Possible change near {change['at_frame'] / rate:.2f} s · {escape(change['from'])} → {escape(change['to'])}</p>"
        )
    parts.append(
        "<details><summary>Key estimates by section</summary><table><thead><tr><th>Time</th><th>Estimate</th><th>Leading pair</th><th>Margin</th></tr></thead><tbody>"
    )
    for row in record["sections"]:
        pair = (
            " / ".join((row["leading"], row["runner_up"]))
            if row.get("leading")
            else "—"
        )
        margin = f"{row['margin']:.3f}" if row["margin"] is not None else "—"
        parts.append(
            f"<tr><td>{span(row)}</td><td>{escape(row['key'] or row['reason'])}</td><td>{escape(pair)}</td><td>{margin}</td></tr>"
        )
    parts.append("</tbody></table></details>")
    if record["triads"]:
        parts.append("<details><summary>Possible major and minor triads</summary><ul>")
        for row in record["triads"]:
            parts.append(f"<li>{span(row)} · {escape(row['chord'])}</li>")
        parts.append("</ul></details>")
    return "".join(parts)
