"""Read-only MIDI onset review for saved working copies."""

from collections import defaultdict
from statistics import median

from inspection import _read_saved
from projects import fingerprint, local, verify_session

PPQ = 960


def analyse_timing(data, grid="sixteenth"):
    """Measure departures from a repeated subdivision, without quantising."""
    if grid not in ("sixteenth", "triplet"):
        raise ValueError("Choose sixteenth or triplet")
    tempo = data["tempo"]
    if data.get("tempo_changes") or type(tempo) is not int or not 20 <= tempo <= 300:
        raise ValueError("Use a fixed whole-number tempo from 20 to 300 BPM")
    step = 240 if grid == "sixteenth" else 320
    ms = 60000 / (tempo * PPQ)
    groups = defaultdict(set)
    for note in data["notes"]:
        tick = note["tick"]
        if type(tick) is not int or not 0 <= tick < data["length"]:
            raise ValueError("Onset outside saved MIDI region")
        slot = (tick + step // 2) // step * step
        groups[note["channel"], slot].add(tick)

    samples = defaultdict(list)
    ambiguous = 0
    for (channel, slot), ticks in groups.items():
        # Collapse simultaneous chords. Omit rolls, flams and crowded slots.
        if len(ticks) != 1:
            ambiguous += 1
            continue
        tick = next(iter(ticks))
        samples[channel, slot % PPQ].append((tick, tick - slot))

    findings = []
    compared = 0
    for (channel, phase), events in samples.items():
        if len(events) < 6:
            continue
        centre = median(d for _, d in events)
        mad = median(abs(d - centre) for _, d in events)
        # Near a slot boundary two adjacent slots can represent one groove.
        if abs(centre) + 3 * mad >= step * .4:
            continue
        threshold = max(25 / ms, 5 * mad, step * .12)
        compared += len(events)
        for tick, offset in events:
            shift = offset - centre
            if abs(shift) < threshold:
                continue
            findings.append({
                "tick": tick, "region_s": round(tick * ms / 1000, 4),
                "channel": channel + 1, "phase_ticks": phase,
                "difference_ticks": shift, "difference_ms": round(shift * ms, 2),
                "usual_offset_ms": round(centre * ms, 2),
                "median_absolute_deviation_ms": round(mad * ms, 2),
                "observations": len(events),
                "severity": "high" if abs(shift) * ms >= 50 else "moderate",
                "confidence": "high" if len(events) >= 12 and mad * ms <= 6 else "moderate",
            })
    findings.sort(key=lambda row: (-abs(row["difference_ms"]), row["tick"], row["channel"]))
    return {
        "grid": grid, "tempo": tempo, "compared_onsets": compared,
        "ambiguous_slots": ambiguous, "flagged": len(findings),
        "findings": findings[:20],
        "status": ("review" if findings else
                   "no outliers" if compared else "insufficient repeated timing"),
        "interpretation": "Audition against adjacent beats. Positive is later than usual. "
                          "Intentional accents can differ. No notes changed.",
    }


def region_timing_review(working: str, region: int, grid: str = "sixteenth") -> dict:
    """Review repeated MIDI onset timing on a verified saved Edit.band. Use a 1-based
    region and sixteenth or triplet grid. Times start at the region, channels at 1.
    Returns up to 20 deviations for audition. No edits or audio playback.
    """
    if region < 1:
        raise ValueError("Region numbers start at one")
    work = local(working)
    verify_session(str(work))
    before = fingerprint(work)
    report = analyse_timing(_read_saved(str(work), False, region), grid)
    verify_session(str(work))
    if fingerprint(work) != before:
        raise ValueError("Working project changed during timing review")
    return {"region": region, "working_sha256": before, **report}
