"""Recheck actual delivered PCM at the original diagnosis windows. No listener verdicts."""

import numpy as np
from scipy.io import wavfile

from diagnosis import _bands
from engineering import db, pcm

HOLD = "Local stem level loss, cancellation or mono compatibility regression"


def _stems(folder, rate, length):
    result = {}
    for name in ("Backing", "Lead"):
        sr, data = wavfile.read(folder / (name + ".wav"), mmap=True)
        if sr != rate or len(data) != length or data.dtype != np.int32:
            raise ValueError("Stem recheck format mismatch")
        result[name.lower()] = data.reshape(length, -1)
    return result


def _mono(x):
    power = float(np.mean(np.square(x, dtype=np.float64)))
    folded = np.mean(x, axis=1, dtype=np.float64)
    return (
        db(np.sqrt(np.mean(folded**2))) - db(np.sqrt(power)) if power > 1e-12 else None
    )


def _sum(a, b):
    a, b = np.broadcast_arrays(a, b)
    power = np.mean(a.astype(float) ** 2 + b.astype(float) ** 2, axis=0)
    summed = np.mean((a.astype(float) + b) ** 2, axis=0)
    return 10 * np.log10(np.maximum(summed, 1e-20) / np.maximum(power, 1e-20)), power


def _compare(item, audio, rate):
    key = item["issue"]
    value = item["evidence"]
    if key == "presence_overlap":
        band = (1000, 1500, 2200, 3200).index(value["band_hz"][0])
        lead = _bands(audio["lead"], rate)[band]
        bed = _bands(audio["backing"], rate)[band]
        before = value["backing_over_lead_db"]
        after = float(bed - lead) if lead > -52 else None
        threshold, unit = 3, "dB backing over lead"
    elif key == "near_full_scale":
        before = value["samples_in_window"]
        after = int(
            np.count_nonzero(
                abs(audio[item["track"]][:, value["channel"] - 1]) >= 0.9999
            )
        )
        threshold, unit = 3, "near-limit samples"
    elif key == "mono_loss":
        before = -value["mono_change_db"]
        measured = _mono(audio[item["track"]])
        after = -measured if measured is not None else None
        threshold, unit = 6, "dB mono loss"
    elif key == "stem_cancellation":
        before = -value["sum_vs_independent_db"]
        summed, power = _sum(audio["backing"], audio["lead"])
        ch = value["channel"] - 1
        after = -float(summed[ch]) if power[ch] > 1e-6 else None
        threshold, unit = 6, "dB cancellation"
    elif key == "steady_tone":
        # A level change alone cannot tell us whether a mains-frequency note was intended.
        x = audio[item["track"]][:, value["channel"] - 1]
        window = np.hanning(len(x))
        level = db(2 * abs(np.fft.rfft(x * window)[value["hz"]]) / window.sum())
        return {
            "status": "listen",
            "unit": f"{value['hz']} Hz peak dBFS",
            "before": value["peak_dbfs"],
            "after": round(level, 2),
        }
    else:
        raise ValueError("Unknown diagnosis cue")
    status = "inconclusive"
    if after is not None:
        if after < threshold:
            status = "below threshold"
        elif after > before + 0.5:
            status = "increased"
        elif after < before - 0.5:
            status = "reduced"
        else:
            status = "persists"
    return {
        "status": status,
        "unit": unit,
        "before": before,
        "after": None if after is None else round(after, 2),
    }


def check_windows(cues, rate, length, arrays, stems=False):
    if any(len(x) != length for x in arrays.values()):
        raise ValueError("Recheck length mismatch")
    results = []
    for item in cues["findings"]:
        start = item["strongest_frame"]
        second = start // rate * rate
        end = next(
            second + i * rate // 4
            for i in range(1, 5)
            if second + i * rate // 4 > start
        )
        if item["issue"] == "steady_tone":
            end = start + rate
        end = min(end, length)
        if not 0 <= start < end:
            raise ValueError("Diagnosis window outside recording")
        audio = {k: v[start:end] for k, v in arrays.items()}
        if stems:
            audio = {k: v.astype(float) / 2**31 for k, v in audio.items()}
        results.append(
            {
                "issue": item["issue"],
                "track": item["track"],
                "start_s": item["strongest_window_s"],
                "end_s": round(end / rate, 4),
                **_compare(item, audio, rate),
            }
        )
    return results


def stem_review(folder, cues, rate, backing, lead, bus_gain_db=0.0):
    n = len(backing)
    if len(lead) != n:
        raise ValueError("Misaligned input stems")
    stems = _stems(folder, rate, n)
    records = check_windows(cues, rate, n, stems, True)
    alerts = []
    for second in range(0, n, rate):
        for i in range(4):
            start = second + i * rate // 4
            end = min(n, second + (i + 1) * rate // 4)
            if end - start < rate // 8:
                break
            a, b = backing[start:end], lead[start:end]
            x, y = (
                stems[k][start:end].astype(float) / 2**31 for k in ("backing", "lead")
            )
            before, p = _sum(a, b)
            after, q = _sum(x, y)

            def alert(kind, ch, old, new, start=start, end=end):
                alerts.append(
                    {
                        "issue": kind,
                        "channel": ch,
                        "start_s": round(start / rate, 4),
                        "end_s": round(end / rate, 4),
                        "before_db": round(float(old), 2),
                        "after_db": round(float(new), 2),
                    }
                )

            for ch in np.flatnonzero(
                (p > 1e-6) & (q > 1e-6) & (after < -6) & (after < before - 1)
            ):
                alert("stem_cancellation", int(ch) + 1, before[ch], after[ch])
            for name, source, processed in (("backing", a, x), ("lead", b, y)):
                initial, final = np.broadcast_arrays(source, processed)
                initial = 10 * np.log10(
                    np.maximum(np.mean(initial.astype(float) ** 2, axis=0), 1e-20)
                )
                final = (
                    10 * np.log10(np.maximum(np.mean(final**2, axis=0), 1e-20))
                    - bus_gain_db
                )
                for ch in np.flatnonzero((initial > -55) & (final < initial - 6)):
                    alert(name + "_level_loss", int(ch) + 1, initial[ch], final[ch])
            if x.shape[1] == 2:
                old, new = _mono(a + b), _mono(x + y)
                if old is not None and new is not None and new < -6 and new < old - 1:
                    alert("mono_loss", None, old, new)
    return {
        "stage": "processed stems before mastering",
        "windows": records,
        "alert_count": len(alerts),
        "alerts": alerts[:60],
    }


def mix_review(path, cues, rate, length):
    sr, x = pcm(path)
    if sr != rate:
        raise ValueError("Recheck sample rate changed")
    return {
        "stage": "selected mix",
        "windows": check_windows(cues, rate, length, {"mix": x}),
        "alert_count": 0,
        "alerts": [],
    }
