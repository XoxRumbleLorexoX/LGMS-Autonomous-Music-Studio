"""Short, unnormalised excerpts of the exact labelled comparison previews."""

import hashlib
import io
import math
import wave

import numpy as np

from bounce import digest


def _comparisons(report, review):
    guard = report.get("revision_check")
    if guard:
        yield "Revision/", "Previous mix", "Proposed revision", guard["comparison"]
        if not guard["keep_parent"] and guard.get("chain_comparison"):
            yield (
                "Revision/Chain",
                "Starting mix",
                "Retained revision",
                guard["chain_comparison"],
            )
    if whole := report.get("whole_mix"):
        yield "OriginalComparison/", "Original balance", "Selected render", whole
    trials = review["trials"]
    for i in reversed(range(len(trials))):
        earlier = i < len(trials) - 1
        prefix = "Review/Earlier" if earlier else "Review/"
        yield (
            prefix,
            "Premaster",
            f"Mastering trial {i + 1}",
            {
                "events": trials[i].get("events", []),
                "previews": review.get("earlier_previews" if earlier else "previews"),
            },
        )


def _ranked(report, review):
    options = []
    for prefix, a, b, comparison in _comparisons(report, review):
        seen = []
        events = sorted(
            comparison.get("events", [])[:100],
            key=lambda e: ("start_frame" not in e, e.get("second", 0)),
        )
        for event in events:
            if "second" not in event:
                continue
            when = float(event["second"])
            if not math.isfinite(when) or when < 0:
                raise ValueError("Invalid comparison time")
            if any(abs(when - other) < 5 for other in seen):
                continue
            options.append(
                (
                    len(seen),
                    "start_frame" not in event,
                    prefix,
                    a,
                    b,
                    comparison["previews"],
                    event,
                )
            )
            seen.append(when)
            if len(seen) == 3:
                break
    selected = sorted(options, key=lambda row: row[:2])[:3]
    # Keep both halves of a repeat available, without displacing technical alerts.
    preview = report.get("transition_preview") or {}
    record = report.get("diagnosis", {}).get("transition_map", {})
    if record.get("repeat_alignment") and preview.get("status") == "preview":
        for edit in preview["edits"]:
            if edit.get("kind") != "repeated_passage":
                continue
            rate = preview["rate"]
            for start, label in (
                (edit["start_frame"], "First occurrence"),
                (
                    edit.get("return_frame", round(edit["return_s"] * 2) * rate // 2),
                    "Later return",
                ),
            ):
                event = {
                    "issue": label + " · repeat preview",
                    "second": start / rate,
                    "start_frame": start,
                    "passage_frames": edit["end_frame"] - edit["start_frame"],
                }
                selected.append(
                    (
                        0,
                        False,
                        "Transition/",
                        "Original",
                        "Adjusted",
                        preview["previews"],
                        event,
                    )
                )
    return selected


def _wav(raw, rate, channels):
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setparams((channels, 3, rate, 0, "NONE", "PCM"))
        w.writeframes(raw)
    return out.getvalue()


def _fold(raw):
    packed = np.frombuffer(raw, dtype=np.uint8).reshape(-1, 3).astype(np.int32)
    samples = packed[:, 0] + 256 * packed[:, 1] + 65536 * (packed[:, 2] ^ 128) - 8388608
    mono = np.rint(samples.reshape(-1, 2).mean(axis=1)).astype("<i4")
    return mono.view(np.uint8).reshape(-1, 4)[:, :3].tobytes()


def build(root, report, review, *, write=False):
    """Compute the same file list and audio hashes on export and on archive verification."""
    from delivery_inventory import _file

    clips = []
    files = {}
    checked = set()
    for index, (_, _, prefix, a, b, levels, event) in enumerate(
        _ranked(report, review), 1
    ):
        if not abs(levels["A"]["lufs"] - levels["B"]["lufs"]) <= 0.2:
            raise ValueError("Unmatched cue previews")
        if write and index == 1:
            (root / "Listen").mkdir(mode=0o700)
        item = {
            "event": event,
            "labels": {"A": a, "B": b},
            "previews": prefix,
            "files": {},
        }
        for side in "AB":
            src = _file(root, prefix + side + ".wav")
            if src not in checked and digest(src) != levels[side]["sha256"]:
                raise ValueError("Listening cue source changed")
            checked.add(src)
            with wave.open(str(src), "rb") as reader:
                channels, width, rate, n = reader.getparams()[:4]
                if width != 3 or channels not in (1, 2) or not 8000 <= rate <= 192000:
                    raise ValueError("Expected mono or stereo 24-bit preview")
                frame = round(float(event["second"]) * rate)
                if not 0 <= frame < n:
                    raise ValueError("Listening cue outside preview")
                start = max(0, min(frame - 2 * rate, n - 5 * rate))
                count = min(5 * rate, n)
                if prefix == "Transition/":
                    start = event["start_frame"]
                    count = min(count, event["passage_frames"])
                    if frame != start or count <= 0 or start + count > n:
                        raise ValueError("Invalid repeated passage clip")
                geometry = {
                    "rate": rate,
                    "channels": channels,
                    "start_frame": start,
                    "frames": count,
                    "cue_frame": frame - start,
                }
                if side == "A":
                    item.update(geometry)
                elif any(item[k] != v for k, v in geometry.items()):
                    raise ValueError("Mismatched listening cue geometry")
                reader.setpos(start)
                raw = reader.readframes(count)
                if len(raw) != count * channels * 3:
                    raise ValueError("Truncated listening cue")
            variants = [(side, raw, channels)]
            if channels == 2 and "mono cancellation" in event["issue"]:
                variants.append(("Mono" + side, _fold(raw), 1))
            for label, pcm, c in variants:
                name = f"Listen/{index:02d}-{label}.wav"
                content = _wav(pcm, rate, c)
                files[name] = hashlib.sha256(content).hexdigest()
                item["files"][label] = name
                if write:
                    with (root / name).open("xb") as stream:
                        stream.write(content)
        clips.append(item)
    return clips, files
