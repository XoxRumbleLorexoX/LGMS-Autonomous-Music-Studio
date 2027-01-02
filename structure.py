"""Read-only arrangement cues on a fixed time grid. No inferred verse or chorus labels."""

from html import escape
from itertools import groupby

import numpy as np
from scipy.fft import rfft

from bounce import digest
from engineering import db, pcm
from projects import media
from repetition import find_returns, include_offsets
from vendor.svedki.analysis.gbanalyze.spectral import BANDS


def _measure(block, rate):
    rms = np.sqrt(np.mean(np.square(block, dtype=np.float64)))
    if len(block) < rate / 4 or rms < 1e-6:
        return db(rms), np.zeros(len(BANDS))
    # Combine channel power so opposing waveforms don't disappear.
    power = np.sum(
        abs(rfft(block * np.hanning(len(block))[:, None], axis=0)) ** 2, axis=1
    )
    bands = np.array(
        [
            power[
                int(np.ceil(lo * len(block) / rate)) : int(
                    np.ceil(hi * len(block) / rate)
                )
            ].sum()
            for lo, hi in BANDS.values()
        ]
    )
    return db(rms), bands / max(1e-20, float(bands.sum()))


def _transitions(levels, bands, active):
    possible = []
    for i in range(4, len(levels) - 3):
        if not active[i - 4 : i + 4].all():
            continue
        before = levels[i - 4 : i]
        after = levels[i : i + 4]
        delta = float(np.median(after) - np.median(before))
        shift = bands[i : i + 4].mean(axis=0) - bands[i - 4 : i].mean(axis=0)
        distance = float(abs(shift).sum() / 2)
        # Require three windows on each side to support a sustained change.
        level_ok = (
            abs(delta) >= 5 and min(np.sign(delta) * (after[:3] - before[-3:])) >= 3
        )
        index = int(np.argmax(abs(shift)))
        changes = bands[i : i + 3, index] - bands[i - 3 : i, index]
        tone_ok = distance >= 0.4 and min(np.sign(shift[index]) * changes) >= 0.18
        if not level_ok and not tone_ok:
            continue
        score = (abs(delta) / 5 if level_ok else 0) + (distance / 0.4 if tone_ok else 0)
        possible.append(
            (
                score,
                i,
                {
                    "at_s": i / 2,
                    "level_change_db": round(delta, 2),
                    "band_shift": round(distance, 3),
                    "band": list(BANDS)[index],
                    "share_change_points": round(float(shift[index]) * 100, 1),
                    "level_cue": bool(level_ok),
                    "balance_cue": bool(tone_ok),
                },
            )
        )
    kept = []
    for _, i, item in sorted(possible, key=lambda p: (-p[0], p[1])):
        if all(abs(i / 2 - other["at_s"]) >= 2 for other in kept):
            kept.append(item)
    return kept


def analyse(x, rate, track, *, repeats=True, sample_offsets=True):
    starts = [i * rate // 2 for i in range((len(x) * 2 + rate - 1) // rate)]
    stops = starts[1:] + [len(x)]
    rows = [_measure(x[a:b], rate) for a, b in zip(starts, stops, strict=True)]
    levels = np.array([row[0] for row in rows])
    bands = np.stack([row[1] for row in rows])
    complete = (np.array(stops) - starts) >= rate // 2
    threshold = max(-70.0, float(np.percentile(levels, 90)) - 40.0)
    active = levels > threshold
    gaps = []
    for quiet, indices in groupby(range(len(starts)), key=lambda i: not active[i]):
        if not quiet:
            continue
        group = list(indices)
        a, b = starts[group[0]], stops[group[-1]]
        if a and b < len(x) and b - a >= rate:
            gaps.append({"start_s": round(a / rate, 4), "end_s": round(b / rate, 4)})
    transitions = _transitions(levels, bands, active & complete)
    top = [item["at_s"] for item in transitions[:3]]
    extra = {}
    if repeats:
        grid = find_returns(x, rate, levels, active & complete)
        if sample_offsets:
            extra["repeat_alignment"] = "sample_offsets_v1"
            grid = include_offsets(x, rate, threshold, grid)
        extra["repeated_passages"] = grid
    return {
        **extra,
        "track": track,
        "duration_s": round(len(x) / rate, 4),
        "window_s": 0.5,
        "rms_dbfs": [round(max(-100.0, v), 2) for v in levels.tolist()],
        "quiet_threshold_dbfs": round(threshold, 2),
        "internal_gap_count": len(gaps),
        "internal_gaps": gaps[:60],
        "transition_count": len(transitions),
        "transitions": sorted(transitions[:60], key=lambda e: e["at_s"]),
        "listen_first_s": top,
        "listening_required": True,
    }


def transition_map(source: str) -> dict:
    """Find repeated passages at different levels, sustained changes in level or frequency balance and interior quiet gaps on a local mix or backing. No edits or artistic judgements."""
    path = media(source)
    if path.suffix.lower() != ".wav":
        raise ValueError("Supply a PCM WAV")
    sha = digest(path)
    rate, x = pcm(path)
    if rate < 16000 or x.size > 32000000:
        raise ValueError("Use 16 kHz or higher up to 32 million channel samples")
    result = analyse(x, rate, "mix")
    if digest(path) != sha:
        raise ValueError("Input changed during transition analysis")
    return {"source_sha256": sha, **result}


def verify_map(source, track, record, *, repeats=True, sample_offsets=True):
    rate, x = pcm(source)
    if not isinstance(record, dict) or record != analyse(
        x, rate, track, repeats=repeats, sample_offsets=sample_offsets
    ):
        raise ValueError("Transition map differs from verified input")


def report_html(record):
    duration = record["duration_s"]
    if duration <= 0:
        return ""
    height = 100
    points = []
    for i, v in enumerate(record["rms_dbfs"]):
        left = i * record["window_s"]
        y = height * (1 + max(-60, min(0, v)) / 60)
        points.extend(
            f"{t * 800 / duration:.2f},{height - y:.2f}"
            for t in (left, min(left + record["window_s"], duration))
        )
    chart = (
        '<svg viewBox="0 0 800 127" width="100%" role="img" aria-label="Half-second RMS levels, from minus 60 to zero dBFS. Vertical lines mark possible transitions."><polygon fill="#387e84" points="0,100 '
        + " ".join(points)
        + ' 800,100"/>'
    )
    for i in range(5):
        pos = i * 200
        anchor = "start" if i == 0 else "end" if i == 4 else "middle"
        chart += f'<line x1="{pos}" x2="{pos}" y1="0" y2="105" stroke="#c2ccdf" opacity="0.35"/><text x="{pos}" y="122" text-anchor="{anchor}" fill="#c2ccdf" font-size="16">{duration * i / 4:.1f} s</text>'
    for gap in record["internal_gaps"]:
        left = gap["start_s"] * 800 / duration
        width = (gap["end_s"] - gap["start_s"]) * 800 / duration
        chart += f'<rect x="{left:.2f}" width="{width:.2f}" height="100" fill="#bfb4fc" opacity="0.35"><title>Quiet gap at {gap["start_s"]:.1f} s</title></rect>'
    for t in record["listen_first_s"]:
        x = t * 800 / duration
        chart += f'<line x1="{x:.2f}" x2="{x:.2f}" y1="0" y2="100" stroke="#ffe08b" stroke-width="2"><title>{t:.1f} s</title></line>'
    parts = [
        "<h3>Arrangement cues · " + escape(record["track"]) + "</h3>",
        chart + "</svg>",
        f"<p>0 to {duration:.2f} s · Half-second RMS level from −60 to 0 dBFS. Gold lines mark priority transitions and lavender spans mark internal quiet gaps. Changes and pauses can be intentional.</p>",
    ]
    if record.get("repeated_passages"):
        parts.append(
            "<h4>Repeated passages</h4><p>Similar audio at different levels. Decide whether each change in level serves the arrangement.</p><ul>"
        )
        for cue in record["repeated_passages"]:
            parts.append(
                f"<li>{cue['first_s']:.3f} s and {cue['return_s']:.3f} s · {cue['duration_s']:.1f} s each · return {cue['return_change_db']:+.2f} dB · minimum waveform correlation {cue['minimum_correlation']:.3f}</li>"
            )
        parts.append("</ul>")
    if record["listen_first_s"]:
        parts.append(
            "<p>Listen first at "
            + " · ".join(f"{t:.1f} s" for t in record["listen_first_s"])
            + ". Check whether the change supports the next phrase.</p>"
        )
    if record["transitions"]:
        parts.append(
            f"<details><summary>Strongest transitions · {len(record['transitions'])} of {record['transition_count']}</summary><ul>"
        )
        for e in record["transitions"]:
            notes = []
            if e["level_cue"]:
                notes.append(f"level {e['level_change_db']:+.1f} dB")
            if e["balance_cue"]:
                notes.append(
                    f"{escape(e['band'])} energy share {e['share_change_points']:+.1f} percentage points"
                )
            parts.append(f"<li>{e['at_s']:.1f} s · " + " · ".join(notes) + "</li>")
        parts.append("</ul></details>")
    if record["internal_gaps"]:
        parts.append(
            f"<details><summary>Internal quiet gaps · {len(record['internal_gaps'])} of {record['internal_gap_count']}</summary><p>Check for a cut-off tail or a deliberate rest.</p><ul>"
        )
        for gap in record["internal_gaps"]:
            parts.append(f"<li>{gap['start_s']:.2f}–{gap['end_s']:.2f} s</li>")
        parts.append("</ul></details>")
    return "".join(parts)
