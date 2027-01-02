"""Local alternatives for saved, authorised chord regions. No GarageBand writes."""

import asyncio
import hashlib
import json
import struct
import tempfile
from pathlib import Path

import numpy as np
from scipy.io import wavfile

from bounce import digest
from composition import vlq
from inspection import _read_saved
from jobs import studio_preferences
from listening import _compare, arrangement_preferences
from projects import fingerprint, local, verify_session
from scores import arrange_score
from timing_review import analyse_timing

CHORDS = {
    (0, 4, 7): "major",
    (0, 3, 7): "minor",
    (0, 3, 6): "diminished",
    (0, 4, 7, 10): "7",
    (0, 4, 7, 11): "major 7",
    (0, 3, 7, 10): "minor 7",
}
NAMES = ["C", "Db", "D", "Eb", "E", "F", "Gb", "G", "Ab", "A", "Bb", "B"]
PPQ = 960


def _matches(pcs):
    return [
        (root, CHORDS[shape])
        for root in pcs
        if (shape := tuple(sorted((pc - root) % 12 for pc in pcs))) in CHORDS
    ]


def _broken_chords(chart, cells):
    """Only infer two consecutive four-note figures inside an aligned half-bar or bar."""
    for beats in (2, 4):
        step = beats * PPQ // 8
        for first in range(0, len(chart), beats):
            window = chart[first:first + beats]
            if any(c["chord"] for c in window):
                continue
            # Each held note can occur in two cells. Never count a sustain twice.
            events = {id(n): n for cell in cells[first:first + beats] for n in cell}
            if len(events) != 8:
                continue
            ordered = sorted(events.values(), key=lambda n: n["tick"])
            if len({n["channel"] for n in ordered}) != 1:
                continue
            start = first * PPQ
            stop = (first + beats) * PPQ
            if any(
                n["tick"] < start
                or abs(n["tick"] - start - i * step) > step // 10
                or not step // 2 <= n["length"] <= step
                or n["tick"] + n["length"] > (ordered[i + 1]["tick"] if i < 7 else stop)
                for i, n in enumerate(ordered)
            ):
                continue
            pattern = [n["pitch"] % 12 for n in ordered]
            if pattern[:4] != pattern[4:] or any(a == b for a, b in zip(pattern, pattern[1:4])):
                continue
            pcs = set(pattern)
            matches = _matches(pcs)
            if len(matches) != 1:
                continue
            root, quality = matches[0]
            for c in window:
                c.update(chord=NAMES[root] + " " + quality, root=root,
                         observed_classes=c["classes"], classes=sorted(pcs),
                         lowest=min(n["pitch"] for n in ordered),
                         velocity=round(np.mean([n["velocity"] for n in ordered])),
                         arpeggio={"start_beat": first, "beats": beats, "step_ticks": step})


def arpeggio_spans(chart):
    return [{**c["arpeggio"], "start_s": c["start_s"], "chord": c["chord"]}
            for c in chart if "arpeggio" in c and c["beat"] == c["arpeggio"]["start_beat"]]


def harmony(data, allow_arpeggios=False):
    if data.get("tempo_changes"):
        raise ValueError("Choose a fixed-tempo project")
    length = data["length"]
    tempo = data["tempo"]
    if type(tempo) is not int or not 20 <= tempo <= 300:
        raise ValueError("Use a whole-number fixed tempo from 20 to 300 BPM")
    if length % (4 * PPQ) or not 4 * PPQ <= length <= 128 * PPQ:
        raise ValueError("Choose 1–32 whole bars of 4/4 chords")
    cells = [[] for _ in range(length // PPQ)]
    for n in data["notes"]:
        start = n["tick"]
        end = start + n["length"]
        if not (
            0 <= start < end <= length
            and 0 <= n["pitch"] <= 127
            and 1 <= n["velocity"] <= 127
            and n["channel"] != 9
        ):
            raise ValueError(
                "Choose a pitched region with valid notes inside its boundaries"
            )
        for beat in range(start // PPQ, (end - 1) // PPQ + 1):
            cells[beat].append(n)
            if len(cells[beat]) > 16:
                raise ValueError("Choose a single chord part")
    chart = []
    for i, cell in enumerate(cells):
        pcs = {n["pitch"] % 12 for n in cell}
        stable = {
            n["pitch"] % 12
            for n in cell
            if n["tick"] <= i * PPQ + 120 and n["tick"] + n["length"] >= i * PPQ + 840
        }
        matches = _matches(pcs)
        entry = {
            "beat": i,
            "start_s": round(i * 60 / tempo, 4),
            "classes": sorted(pcs),
            "chord": None,
        }
        if pcs == stable and len(matches) == 1:
            root, quality = matches[0]
            entry.update(
                chord=NAMES[root] + " " + quality,
                root=root,
                velocity=round(np.mean([n["velocity"] for n in cell])),
                lowest=min(n["pitch"] for n in cell),
            )
        chart.append(entry)
    if allow_arpeggios:
        _broken_chords(chart, cells)
    if not any(c["chord"] for c in chart):
        if allow_arpeggios:
            raise ValueError("No supported chords or repeated arpeggios. Leave the region unchanged")
        raise ValueError("No stable supported block chords. Leave the region unchanged")
    return chart


FEELS = ("sparse", "driving", "swing")
ARRANGEMENT_MODES = (*FEELS, "compare", "learn", "compare_swing", "learn_swing")


def _swing_parts(chart):
    """Two-to-one eighths on a 480 tick grid. Every pickup belongs to its current chord."""
    bass, pluck, kit = [], [], []
    previous = None
    for index, chord in enumerate(chart):
        if not chord["chord"]:
            previous = None
            continue
        bar, beat = divmod(index, 4)
        end_phrase = bar % 4 == 3 and beat == 3
        changed = not index or chord["chord"] != chart[index - 1]["chord"]
        following = chart[index + 1] if index + 1 < len(chart) else None
        velocity = min(108, max(38, chord["velocity"]))

        def add(track, tick, length, pitch, weight, index=index, velocity=velocity):
            track.append(dict(start=index + tick / 480, duration=length / 480,
                              pitch=pitch, velocity=round(velocity * weight)))

        if chord["lowest"] >= 48:
            anchor = 36 + chord["lowest"] % 12
            if changed or beat in (0, 2):
                add(bass, 0, 270, anchor, 0.87 if beat == 0 else 0.76)
            if (following and following["chord"] and following["lowest"] >= 48
                    and following["chord"] != chord["chord"]):
                destination = 36 + following["lowest"] % 12
                choices = [p for p in range(33, 48) if p % 12 in chord["classes"]
                           and p not in (anchor, destination) and abs(p - anchor) <= 7]
                if choices:
                    pickup = min(choices, key=lambda p: (abs(p - destination), abs(p - anchor)))
                    if abs(pickup - destination) <= 5:
                        add(bass, 320, 120, pickup, 0.61)

        if beat in (1, 3) or (beat == 2 and bar % 2):
            # Keep each response close to the last, with a small four-bar contour.
            target = (72, 76, 74, 69)[bar % 4] + (2 if beat == 1 else -2)
            options = [p for p in range(64, 82) if p % 12 in chord["classes"]]
            def cost(p):
                step = abs(p - previous) if previous is not None else 0
                return (max(0, step - 5), abs(p - target) + 3 * (p == previous), step)
            previous = min(options, key=cost)
            add(pluck, 320, 120, previous, 0.47 if beat == 2 else 0.6)

        if beat in (0, 2):
            add(kit, 0, 60, 36, 1.0 if beat == 0 else 0.77)
        else:
            add(kit, 0, 60, 38, 0.82 if beat == 3 else 0.73)
        add(kit, 0, 60, 42, 0.52 if beat % 2 == 0 else 0.41)
        if end_phrase:
            add(kit, 160, 60, 38, 0.34)
            add(kit, 320, 60, 38, 0.63)
        elif beat == 1 and bar % 2:
            add(kit, 320, 60, 36, 0.58)
        add(kit, 320, 60, 42, 0.30 if beat % 2 == 0 else 0.36)
    return {k: v for k, v in (("Bass", bass), ("Pluck", pluck), ("Drums", kit)) if v}


def parts_for(chart, feel):
    if feel == "swing":
        return _swing_parts(chart)
    if feel not in FEELS:
        raise ValueError("Choose sparse, driving or swing")
    driving = feel == "driving"
    bass, pluck, kit = [], [], []
    previous = 72
    for i, c in enumerate(chart):
        if not c["chord"]:
            continue
        beat = i % 4
        bar = i // 4
        changed = not i or chart[i - 1]["chord"] != c["chord"]
        velocity = min(102, max(38, c["velocity"]))

        def add(track, offset, duration, pitch, weight, i=i, velocity=velocity):
            track.append(
                {
                    "start": i + offset,
                    "duration": duration,
                    "pitch": pitch,
                    "velocity": max(1, round(velocity * weight)),
                }
            )

        if c["lowest"] >= 48 and (changed or beat in (0, 2) or driving and beat == 3):
            add(
                bass,
                0,
                0.75 if not driving else 0.625,
                36 + c["lowest"] % 12,
                0.83 if beat == 0 else 0.72,
            )
        if beat in ((1, 2, 3) if driving else (3,)):
            choices = [p for p in range(64, 81) if p % 12 in c["classes"]]
            target = previous + (3 if (bar + beat) % 2 else -4)
            pitch = min(choices, key=lambda p: (abs(p - target), abs(p - 72)))
            previous = pitch
            add(pluck, 0.5, 0.25, pitch, 0.56)
        if beat == 0 or beat == 2 and (driving or bar % 2):
            add(kit, 0, 0.125, 36, 1.0)
        if beat in (1, 3):
            add(kit, 0, 0.125, 38 if driving else 37, 0.78)
        if driving and beat == 1 and bar % 2 == 1:
            add(kit, 0.75, 0.125, 36, 0.65)
        if driving:
            add(kit, 0, 0.125, 42, 0.38)
        add(kit, 0.5, 0.125, 42, 0.52 if beat % 2 == 0 else 0.43)
    return {k: v for k, v in (("Bass", bass), ("Pluck", pluck), ("Drums", kit)) if v}


def sketches(root, data, parts):
    """Render a synthetic timing guide. No project audio, presets or recordings."""
    rate = 48000 if any(n["pitch"] >= 114 for n in data["notes"]) else 24000
    seconds = 60 / data["tempo"]
    # Leave a short silent tail for sub-second regions so the meter can read them.
    size = max(rate, round(rate * seconds * data["length"] / PPQ))
    base = np.zeros(size, dtype=np.float32)
    extra = np.zeros_like(base)
    rng = np.random.default_rng(77)

    def play(out, name, start, duration, pitch, velocity):
        pos = round(start * seconds * rate)
        n = min(size - pos, round(duration * seconds * rate))
        if n < 2:
            return
        t = np.arange(n) / rate
        if name == "Drums":
            noise = rng.standard_normal(n)
            if pitch == 36:
                y = np.sin(2 * np.pi * (54 * t + 1.4 * (1 - np.exp(-65 * t)))) * np.exp(
                    -20 * t
                )
            elif pitch == 42:
                y = np.diff(noise, prepend=0) * 0.12 * np.exp(-78 * t)
            else:
                y = (0.33 * noise + 0.5 * np.sin(2 * np.pi * 188 * t)) * np.exp(-35 * t)
        else:
            phase = 2 * np.pi * 440 * 2 ** ((pitch - 69) / 12) * t
            harmonic = 0.2 if 880 * 2 ** ((pitch - 69) / 12) < rate / 2 else 0.0
            y = (np.sin(phase) + harmonic * np.sin(2 * phase)) * np.exp(
                -t * {"Guide": 1.4, "Bass": 2, "Pluck": 9}[name]
            )
            y *= 0.48 if name == "Guide" else 0.9
        fade = min(150, n // 2)
        y[:fade] *= np.linspace(0, 1, fade)
        y[-fade:] *= np.linspace(1, 0, fade)
        out[pos : pos + n] += y * velocity / 127

    for n in data["notes"]:
        play(
            base, "Guide", n["tick"] / PPQ, n["length"] / PPQ, n["pitch"], n["velocity"]
        )
    for name, events in parts.items():
        for event in events:
            play(extra, name, **event)
    extra += base
    gain = 26000 / max(float(np.max(abs(base))), float(np.max(abs(extra))), 0.001)
    for name, x in (("Guide", base), ("WithParts", extra)):
        with (root / (name + ".wav")).open("xb") as f:
            wavfile.write(f, rate, np.rint(x * gain).astype(np.int16))


def check_layers(path, layers, programs):
    """Compare the writer's complete instrumental tracks to the planned MIDI events."""
    data = path.read_bytes()
    if (
        data[:14] != b"MThd" + struct.pack(">IHHH", 6, 1, len(layers) + 1, 480)
        or data[14:18] != b"MTrk"
    ):
        raise ValueError("Unexpected backing MIDI header")
    pos = 22 + int.from_bytes(data[18:22], "big")
    for index, (name, notes) in enumerate(layers.items()):
        channel = 9 if name == "Drums" else index
        track = bytearray(b"\x00\xff\x03" + vlq(len(name)) + name.encode("ascii"))
        if name in programs:
            track.extend([0, 0xC0 | channel, programs[name]])
        events = []
        for n in notes:
            tick = round(n["start"] * 480)
            end = tick + round(n["duration"] * 480)
            events.append((tick, bytes([0x90 | channel, n["pitch"], n["velocity"]])))
            events.append((end, bytes([0x80 | channel, n["pitch"], 0])))
        last = 0
        for tick, msg in sorted(events):
            track.extend(vlq(tick - last) + msg)
            last = tick
        track.extend(b"\x00\xff\x2f\x00")
        chunk = b"MTrk" + len(track).to_bytes(4, "big") + track
        if data[pos : pos + len(chunk)] != chunk:
            raise ValueError("MIDI events differ from arrangement for " + name)
        pos += len(chunk)
    if pos != len(data):
        raise ValueError("Unexpected MIDI data")
    return hashlib.sha256(data).hexdigest()


async def region_arrangement(
    working: str, region: int, key: str, feel: str = "sparse", preview: bool = True,
    allow_arpeggios: bool = False,
) -> dict:
    """Build separate accompaniment MIDI for a saved 4/4 constant-tempo block-chord region on Edit.band. Set allow_arpeggios for repeated four-note eighth or sixteenth figures. Region is 1-based. Key sets MIDI metadata. Use sparse, driving or swing. Compare or compare_swing pairs sparse with driving or swing. Learn or learn_swing uses the matching personal comparisons or sparse by default. Preview makes a blind synthetic guide comparison, never a real GarageBand bounce. No import."""
    if region < 1 or not key.strip():
        raise ValueError("Supply a saved region number and key signature")
    work = local(working)
    await asyncio.to_thread(verify_session, str(work))
    before = await asyncio.to_thread(fingerprint, work)
    data = await asyncio.to_thread(_read_saved, str(work), False, region)
    chart = harmony(data, allow_arpeggios)
    compare = feel in ("compare", "compare_swing")
    alternative = "swing" if feel in ("compare_swing", "learn_swing") else "driving"
    if feel not in ARRANGEMENT_MODES or (compare and not preview):
        raise ValueError("Choose a supported feel and enable previews for comparisons")
    style = studio_preferences().get("style", "").strip().casefold()
    preference = (
        await asyncio.to_thread(arrangement_preferences, style, alternative)
        if feel in ("learn", "learn_swing")
        else None
    )
    selected = (
        (preference["recommendation"] or "sparse")
        if preference
        else ("sparse" if compare else feel)
    )
    root = Path(tempfile.mkdtemp(prefix="Arrangement-", dir=work.parent))
    midi, layers, score, sha = await backing(root, chart, selected, key, data)
    exports = {str(midi): sha}
    evidence = {
        "working_sha256": before,
        "region": region,
        "tempo": data["tempo"],
        "key_metadata": key,
        "feel": selected,
        "preference": preference,
        "chart": chart,
        "arpeggios": arpeggio_spans(chart),
        "layers": layers,
        "midi_sha256": sha,
        "imported": False,
        "timing": "relative to region start",
        "preview": None,
    }
    if preview:
        await asyncio.to_thread(sketches, root, data, layers)
        pair = ["guide", selected]
        sources = [root / "Guide.wav", root / "WithParts.wav"]
        if compare:
            other = root / alternative.capitalize()
            other.mkdir(mode=0o700)
            alt, extra, _, other_sha = await backing(other, chart, alternative, key, data)
            exports[str(alt)] = other_sha
            await asyncio.to_thread(sketches, other, data, extra)
            evidence["alternative"] = {
                "feel": alternative,
                "output": str(alt),
                "layers": extra,
                "midi_sha256": other_sha,
            }
            pair = ["sparse", alternative]
            sources = [root / "WithParts.wav", other / "WithParts.wav"]
        context = {
            "pair": pair,
            "style": style,
            "inputs": [
                hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest(),
                before,
            ],
            "midi": exports,
            "expected": [digest(path) for path in sources],
        }
        evidence["preview"] = {
            "kind": "synthetic MIDI guide only",
            "trial": await asyncio.to_thread(_compare, *sources, arrangement=context),
        }
    await asyncio.to_thread(verify_session, str(work))
    if await asyncio.to_thread(fingerprint, work) != before or any(
        digest(Path(path)) != expected for path, expected in exports.items()
    ):
        raise ValueError("Session or generated MIDI changed during arrangement")
    with (root / "Arrangement.json").open("x") as out:
        json.dump(evidence, out, allow_nan=False, indent=2)
    return {
        "output": str(midi),
        "feel": selected,
        "alternative": evidence.get("alternative", {}).get("output"),
        "evidence": str(root / "Arrangement.json"),
        "parts": list(layers),
        "notes": score["metadata"]["note_on_count"],
        "arpeggios": evidence["arpeggios"],
        "supported_beats": sum(c["chord"] is not None for c in chart),
        "total_beats": len(chart),
        "preview": evidence["preview"],
        "imported": False,
    }


async def backing(root, chart, feel, key, data):
    layers = parts_for(chart, feel)
    programs = {"Bass": 33, "Pluck": 24}
    parts = [
        {
            "name": name,
            "clips": {"Region": events},
            **(
                {"percussion": True} if name == "Drums" else {"program": programs[name]}
            ),
        }
        for name, events in layers.items()
    ]
    midi = root / "Backing.mid"
    score = await arrange_score(
        [{"name": "Region", "bars": len(chart) // 4}],
        parts,
        str(midi),
        key,
        "4/4",
        data["tempo"],
    )
    if score["metadata"]["tracks"] != len(parts) + 1:
        raise ValueError("Unexpected MIDI track count")
    return midi, layers, score, check_layers(midi, layers, programs)


async def project_sketch(working, metadata, key, region, feel, allow_arpeggios=False):
    """Choose by supported chord coverage. Leave the completed audio review intact."""
    work = local(working)
    await asyncio.to_thread(verify_session, str(work))
    before = await asyncio.to_thread(fingerprint, work)
    candidates = [
        item["index"] for item in metadata["regions"] if 3 <= item["notes"] <= 10000
    ]
    scan = [region] if region else candidates[:8]
    scores = []
    for index in scan:
        score = {"region": index}
        scores.append(score)
        try:
            data = await asyncio.to_thread(_read_saved, working, False, index)
            score["timing"] = analyse_timing(data)
            chart = harmony(data, allow_arpeggios)
        except ValueError as exc:
            score["skipped"] = str(exc)
            continue
        hits = sum(c["chord"] is not None for c in chart)
        score.update(supported=hits, total=len(chart))
    ranked = [
        s
        for s in scores
        if s.get("supported", 0) and (region or s["supported"] * 4 >= 3 * s["total"])
    ]
    result = {
        "included_in_bounce": False,
        "scanned": scores,
        "unscanned": 0 if region else max(0, len(candidates) - 8),
        "status": "no eligible chord region",
    }
    if ranked:
        choice = max(
            ranked, key=lambda s: (s["supported"], s["supported"] / s["total"])
        )
        sketch = await region_arrangement(working, choice["region"], key, feel,
                                          allow_arpeggios=allow_arpeggios)
        result.update(status="separate sketch", region=choice["region"], sketch=sketch)
    await asyncio.to_thread(verify_session, str(work))
    if await asyncio.to_thread(fingerprint, work) != before:
        raise ValueError("Working project changed during region selection")
    return result
