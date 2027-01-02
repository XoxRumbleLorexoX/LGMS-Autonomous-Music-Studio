"""Timestamped observations of unprocessed input. No edits or listening verdicts."""

import itertools

import numpy as np
from scipy.fft import rfft

from engineering import db

GUIDE = {
    "near_full_scale": (
        "high",
        "high",
        "Samples approach the digital limit. A loud transient can also cause this.",
        "Inspect the waveform for flat peaks and audition for distortion.",
        "Find possible overload before adding gain.",
    ),
    "mono_loss": (
        "high",
        "high",
        "Left and right content cancels on fold-down.",
        "Switch to mono here and check polarity or stereo delays on a copy.",
        "Keep the focal sound audible in mono.",
    ),
    "presence_overlap": (
        "medium",
        "medium",
        "The backing dominates a strong vocal frequency band.",
        "Compare consonants before and after a small backing reduction here.",
        "Improve lead clarity without raising the whole vocal.",
    ),
    "stem_cancellation": (
        "high",
        "high",
        "The two sources contain opposing waveforms in this channel.",
        "Solo each stem and check for duplicated material, polarity and timing before combining them.",
        "Prevent a level drop when the parts play together.",
    ),
    "steady_tone": (
        "low",
        "low",
        "A persistent narrow tone could be mains hum or an intentional bass note.",
        "Check gaps and solo the source before considering a notch.",
        "Avoid removing intended low end.",
    ),
}


def _bands(block, rate):
    n = len(block)
    window = np.hanning(n).astype(np.float32)
    power = np.mean(
        abs(rfft(block * window[:, None], axis=0)) ** 2, axis=1, dtype=np.float64
    )
    power *= 2 / (n * float(np.sum(window**2)))
    edges = np.ceil(np.array([1000, 1500, 2200, 3200, 4500]) * n / rate).astype(int)
    return np.array(
        [
            10 * np.log10(max(1e-16, power[a:b].sum()))
            for a, b in itertools.pairwise(edges)
        ]
    )


def _tones(block):
    # A one-second FFT has bins one Hz apart. Compare with local sidebands.
    window = np.hanning(len(block)).astype(np.float32)
    magnitude = abs(rfft(block * window[:, None], axis=0))[:80]
    for hz in (50, 60):
        channel = int(np.argmax(magnitude[hz]))
        line = magnitude[:, channel]
        level = db(2 * line[hz] / window.sum())
        nearby = np.r_[line[hz - 7 : hz - 2], line[hz + 3 : hz + 8]]
        contrast = db(line[hz]) - db(max(nearby))
        if (
            level > -65
            and contrast >= 20
            and line[hz] > max(line[hz - 1], line[hz + 1])
        ):
            yield hz, channel + 1, level, contrast


def diagnose(source, rate, voice=None):
    """Measure windows on the original time axis and retain up to 60 ranked events."""
    tracks = {"mix": source} if voice is None else {"backing": source, "lead": voice}
    if voice is not None and len(voice) != len(source):
        raise ValueError("Align stems before diagnosis")
    events = []
    last = {}

    def observe(kind, track, start, end, strength, evidence, detail=None):
        key = (kind, track, detail)
        prior = last.get(key)
        if prior and prior["end"] == start:
            prior["end"] = end
            if strength > prior["strength"]:
                prior.update(strength=strength, evidence=evidence, peak=start)
            return
        item = {
            "kind": kind,
            "track": track,
            "start": start,
            "end": end,
            "peak": start,
            "strength": strength,
            "evidence": evidence,
        }
        events.append(item)
        last[key] = item

    edges = (1000, 1500, 2200, 3200, 4500)
    for second in range(0, len(source), rate):
        for name, x in tracks.items():
            block = x[second : second + rate]
            if len(block) == rate:
                for hz, ch, level, contrast in _tones(block):
                    observe(
                        "steady_tone",
                        name,
                        second,
                        second + rate,
                        level,
                        {
                            "hz": hz,
                            "channel": ch,
                            "peak_dbfs": round(level, 2),
                            "contrast_db": round(contrast, 2),
                        },
                        (hz, ch),
                    )
        for i in range(4):
            start = second + i * rate // 4
            end = min(second + (i + 1) * rate // 4, len(source))
            if end <= start:
                break
            for name, x in tracks.items():
                block = x[start:end]
                counts = np.count_nonzero(abs(block) >= 0.9999, axis=0)
                for ch in np.flatnonzero(counts >= 3):
                    count = int(counts[ch])
                    observe(
                        "near_full_scale",
                        name,
                        start,
                        end,
                        count,
                        {"channel": int(ch) + 1, "samples_in_window": count},
                        int(ch),
                    )
                if block.shape[1] == 2:
                    rms = np.sqrt(np.mean(np.square(block, dtype=np.float64)))
                    if rms > 0.001:
                        change = db(
                            np.sqrt(np.mean(block.mean(axis=1, dtype=np.float64) ** 2))
                        ) - db(rms)
                        if change < -6:
                            observe(
                                "mono_loss",
                                name,
                                start,
                                end,
                                -change,
                                {"mono_change_db": round(change, 2)},
                            )
            if voice is not None and end - start >= rate // 8:
                # Independent signals add in power. A large deficit indicates cancellation.
                a, b = source[start:end], voice[start:end]
                expected = np.mean(np.square(a, dtype=np.float64), axis=0) + np.mean(
                    np.square(b, dtype=np.float64), axis=0
                )
                measured = np.mean(np.square(a + b, dtype=np.float64), axis=0)
                for ch in np.flatnonzero(
                    (expected > 1e-6) & (measured < expected * 10 ** (-6 / 10))
                ):
                    loss = db(np.sqrt(measured[ch])) - db(np.sqrt(expected[ch]))
                    observe(
                        "stem_cancellation",
                        "lead + backing",
                        start,
                        end,
                        -loss,
                        {
                            "channel": int(ch) + 1,
                            "sum_vs_independent_db": round(loss, 2),
                        },
                        int(ch),
                    )
                lead = _bands(voice[start:end], rate)
                band = int(np.argmax(lead))
                if lead[band] > -52:
                    bed = _bands(source[start:end], rate)
                    delta = float(bed[band] - lead[band])
                    if delta >= 3:
                        observe(
                            "presence_overlap",
                            "lead + backing",
                            start,
                            end,
                            delta,
                            {
                                "band_hz": list(edges[band : band + 2]),
                                "backing_over_lead_db": round(delta, 2),
                                "lead_dbfs": round(float(lead[band]), 2),
                            },
                            band,
                        )

    eligible = [
        e
        for e in events
        if e["kind"] != "steady_tone" or e["end"] - e["start"] >= 3 * rate
    ]
    eligible.sort(
        key=lambda e: (("high", "medium", "low").index(GUIDE[e["kind"]][0]), e["start"])
    )
    # Rank by severity and duration. Prefer one example per issue and track
    # within each severity so repeated peaks cannot hide other high-risk cues.
    levels = ("high", "medium", "low")
    ranked = sorted(
        range(len(eligible)),
        key=lambda i: (
            levels.index(GUIDE[eligible[i]["kind"]][0]),
            levels.index(GUIDE[eligible[i]["kind"]][1]),
            eligible[i]["start"] - eligible[i]["end"],
            i,
        ),
    )
    groups = set()
    priority_order = {}
    for index in ranked:
        item = eligible[index]
        group = item["kind"], item["track"]
        priority_order[index] = levels.index(GUIDE[item["kind"]][0]), group in groups
        groups.add(group)
    priorities = sorted(ranked, key=priority_order.__getitem__)[:3]
    remaining = (i for i in range(len(eligible)) if i not in priorities)
    shown = sorted(priorities + list(itertools.islice(remaining, 60 - len(priorities))))
    findings = []
    for index in shown:
        e = eligible[index]
        severity, confidence, cause, action, benefit = GUIDE[e["kind"]]
        findings.append(
            {
                "track": e["track"],
                "issue": e["kind"],
                "start_s": round(e["start"] / rate, 4),
                "end_s": round(e["end"] / rate, 4),
                "strongest_frame": e["peak"],
                "strongest_window_s": round(e["peak"] / rate, 4),
                "severity": severity,
                "confidence": confidence,
                "evidence": e["evidence"],
                "possible_cause": cause,
                "suggested_check": action,
                "expected_benefit": benefit,
            }
        )
    return {
        "stage": "before_processing",
        "event_count": len(eligible),
        "findings": findings,
        "listening_order": [shown.index(i) for i in priorities],
        "listening_required": True,
    }
