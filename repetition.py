"""Find level differences between aligned copies, without assigning musical labels."""

import numpy as np
from scipy.ndimage import maximum_filter1d

from engineering import db

WIDTH = 8


def _score(a, b):
    # Check every channel separately. A loud common centre must not hide a
    # completely different part on the quieter side.
    correlations = []
    for first, second in zip(a.T, b.T, strict=True):
        x = first.astype(np.float64)
        y = second.astype(np.float64)
        x -= x.mean()
        y -= y.mean()
        xx = np.sum(x * x)
        yy = np.sum(y * y)
        if max(xx, yy) < len(x) * 1e-12:
            continue
        if min(xx, yy) == 0:
            return 0.0
        correlations.append(float(np.sum(x * y) / np.sqrt(xx * yy)))
    return min(correlations, default=0.0)


def find_returns(x, rate, levels, usable):
    """Shortlist half-second grid matches, then confirm every half-second of PCM."""
    if len(levels) < WIDTH * 2:
        return []
    starts = np.arange(len(levels)) * rate // 2
    windows = np.lib.stride_tricks.sliding_window_view(levels, WIDTH)
    active = np.lib.stride_tricks.sliding_window_view(usable, WIDTH).all(axis=1)
    # Reject stationary tones, long rests and windows without level movement.
    eligible = np.flatnonzero(active & (np.ptp(windows, axis=1) >= 3))
    if len(eligible) < 2:
        return []
    # Coarse screening stays linear in memory even at the longest allowed duration.
    offsets = np.linspace(0, rate * 4 - 2, 127, dtype=int)
    features = (
        x[starts[eligible, None] + offsets]
        .reshape(len(eligible), -1)
        .astype(np.float64)
    )
    features /= np.maximum(np.linalg.norm(features, axis=1, keepdims=True), 1e-16)
    means = windows.mean(axis=1)
    candidates = []
    for k, i in enumerate(eligible):
        delta = means[eligible] - means[i]
        others = np.flatnonzero(
            (eligible >= i + WIDTH) & (abs(delta) >= 2.5) & (abs(delta) <= 12)
        )
        if not len(others):
            continue
        scores = np.einsum("ij,j->i", features[others], features[k])
        for idx in np.argsort(-scores, kind="stable")[:3]:
            if scores[idx] < 0.95:
                break
            j = eligible[others[idx]]
            if max(abs(windows[i] - windows[j] + (means[j] - means[i]))) <= 0.8:
                candidates.append((int(i), int(j)))
    matches = []
    used = np.zeros(len(levels), dtype=bool)
    for i, j in candidates:
        if len(matches) >= 8:
            break
        if used[i : i + WIDTH].any() or used[j : j + WIDTH].any():
            continue
        scores = []
        delta = means[j] - means[i]
        for k in range(min(j - i, len(levels) - j)):
            a, b = i + k, j + k
            if (
                used[a]
                or used[b]
                or not (usable[a] and usable[b])
                or abs(levels[b] - levels[a] - delta) > 0.8
            ):
                break
            first = x[starts[a] : starts[a] + rate // 2]
            second = x[starts[b] : starts[b] + rate // 2]
            corr = _score(first, second)
            if corr < 0.97:
                break
            scores.append(corr)
        n = len(scores)
        if n < WIDTH:
            continue
        used[i : i + n] = True
        used[j : j + n] = True
        matches.append(
            {
                "first_s": i / 2,
                "return_s": j / 2,
                "duration_s": n / 2,
                "return_change_db": round(
                    float(np.median(levels[j : j + n] - levels[i : i + n])), 2
                ),
                "minimum_correlation": round(min(1.0, min(scores)), 5),
            }
        )
    return matches


def _energy(x):
    return float(np.einsum("ij,ij->", x, x, dtype=np.float64))


def _level(x):
    return db(np.sqrt(_energy(x) / x.size) / 2**31)


def _landmarks(x, rate):
    """Peaks with distinctive neighbouring intervals, in bounded blocks."""
    span = round(rate * 0.04)
    peaks = []
    for start in range(0, len(x), rate * 8):
        end = min(len(x), start + rate * 8)
        left = max(0, start - span)
        local = np.max(np.abs(x[left : end + span]), axis=1)
        high = maximum_filter1d(local, 2 * span + 1, mode="constant")
        # Choose the first peak in a tied neighbourhood. Skip plateaus.
        mask = (local == high) & (local > 0.001)
        mask[1:] &= local[1:] > local[:-1]
        candidates = np.flatnonzero(mask)
        previous = -span
        for i in candidates:
            if i - previous < span or not start <= left + i < end:
                continue
            frame = int(left + i)
            if not peaks or frame - peaks[-1] >= span:
                peaks.append(frame)
            previous = i
    return peaks


def _offset_seeds(x, rate):
    peaks = _landmarks(x, rate)
    groups = {}
    for a, b, c in zip(peaks, peaks[1:], peaks[2:]):
        if c - a > rate or b - a == c - b:
            continue
        groups.setdefault((b - a, c - b), []).append(b)
    votes = {}
    for group in groups.values():
        if not 2 <= len(group) <= 8:
            continue
        for i, a in enumerate(group):
            channel = int(np.argmax(abs(x[a])))
            for b in group[i + 1 :]:
                if b - a < rate * 4:
                    continue
                scale = float(x[b, channel]) / float(x[a, channel])
                if 0.24 <= scale <= 0.76 or 1.31 <= scale <= 4.1:
                    votes.setdefault(b - a, []).append(a)
    runs = []
    for lag, points in votes.items():
        ordered = sorted(points)
        begin = 0
        for idx in range(1, len(ordered) + 1):
            if idx < len(ordered) and ordered[idx] - ordered[idx - 1] < rate:
                continue
            if idx - begin >= 8 and ordered[idx - 1] - ordered[begin] >= rate * 2:
                runs.append((idx - begin, ordered[(begin + idx) // 2], lag))
            begin = idx
    return sorted(runs, key=lambda r: (-r[0], r[1], r[2]))[:24]


def _bounds(x, rate, seed, lag):
    # Estimate the level ratio around a shared peak. Allow 16-bit sample rounding.
    left = max(0, seed - rate // 50)
    right = min(len(x) - lag, seed + rate // 50)
    a = x[left:right].astype(np.float64)
    b = x[left + lag : right + lag]
    gain = np.sum(a * b) / max(_energy(a), 1e-16)
    if not 0.24 <= gain <= 4.1:
        return None
    tolerance = (1 + gain) / 32768

    def mismatches(start, end):
        return np.flatnonzero(
            np.any(
                abs(x[start:end] * gain - x[start + lag : end + lag]) > tolerance,
                axis=1,
            )
        )

    start = seed
    while start:
        lower = max(0, start - rate)
        wrong = mismatches(lower, start)
        if len(wrong):
            start = lower + int(wrong[-1]) + 1
            break
        start = lower
    end = seed
    while end < len(x) - lag and end - start <= lag:
        upper = min(end + rate, len(x) - lag)
        wrong = mismatches(end, upper)
        if len(wrong):
            end += int(wrong[0])
            break
        end = upper
    if not rate * 4 <= end - start <= lag:
        return None
    return start, end


def _segments(start, end, size, minimum):
    """Merge a final short tail into the preceding correlation window."""
    while start < end:
        stop = min(end, start + size)
        if end - stop < minimum:
            stop = end
        yield start, stop
        start = stop


def _confirm(x, rate, start, end, lag, threshold):
    levels = []
    changes = []
    scores = []
    for i, j in _segments(start, end, rate // 2, rate // 4):
        a, b = x[i:j], x[i + lag : j + lag]
        before = db(np.sqrt(_energy(a) / a.size))
        after = db(np.sqrt(_energy(b) / b.size))
        score = _score(a, b)
        if min(before, after) <= threshold or score < 0.97:
            return None
        levels.append(before)
        changes.append(after - before)
        scores.append(score)
    change = float(np.median(changes))
    if np.ptp(levels) < 3 or not 2.5 <= abs(change) <= 12 or np.ptp(changes) > 0.8:
        return None
    return {
        "first_s": round(start / rate, 7),
        "return_s": round((start + lag) / rate, 7),
        "duration_s": round((end - start) / rate, 7),
        "first_frame": start,
        "return_frame": start + lag,
        "frames": end - start,
        "return_change_db": round(change, 2),
        "minimum_correlation": round(min(1.0, min(scores)), 5),
    }


def include_offsets(x, rate, threshold, grid):
    if len(x) < 8 * rate:
        return grid
    found = []
    occupied = []

    def add(cue):
        first, second, size = _frames(cue, rate)
        spans = [(i, i + size) for i in (first, second)]
        if any(a < d and c < b for a, b in spans for c, d in occupied):
            return
        occupied.extend(spans)
        found.append(cue)

    for _, seed, lag in _offset_seeds(x, rate):
        if len(found) >= 8:
            break
        if any(a <= seed < b or a <= seed + lag < b for a, b in occupied):
            continue
        bounds = _bounds(x, rate, seed, lag)
        if bounds and (cue := _confirm(x, rate, *bounds, lag, threshold)):
            add(cue)
    for cue in grid:
        if len(found) >= 8:
            break
        add(cue)
    return sorted(found, key=lambda cue: cue["first_s"])


def _frames(match, rate):
    if "first_frame" in match:
        return match["first_frame"], match["return_frame"], match["frames"]
    return tuple(
        round(match[key] * 2) * rate // 2
        for key in ("first_s", "return_s", "duration_s")
    )


def soften_first(x, rate, record):
    """Audition a softer first occurrence. Never boost the later passage."""
    options = [
        m for m in record.get("repeated_passages", []) if m["return_change_db"] <= -2.5
    ]
    if not options:
        return []
    match = min(options, key=lambda m: m["return_change_db"])
    first, second, duration = _frames(match, rate)
    if not (
        duration >= rate * 4
        and 0 <= first <= second - duration
        and second + duration <= len(x)
    ):
        raise ValueError("Invalid repeated passage bounds")
    a = x[first : first + duration]
    b = x[second : second + duration]
    old = _level(b) - _level(a)
    # A short final fragment needs enough neighbouring samples for correlation.
    # Keep exact legacy block boundaries for grid-only replay.
    minimum = rate // 4 if "first_frame" in match else 0
    if old > -2.25 or any(
        _score(a[i:j], b[i:j]) < 0.97 for i, j in _segments(0, duration, rate, minimum)
    ):
        return []
    # Limit programme-level change when the earlier passage dominates the mix.
    share = _energy(a) / max(1.0, _energy(x))
    cut = min(1.5, 0.42 / max(share, 0.01))
    edge = round(0.25 * rate)
    ramp = (1 - np.cos(np.linspace(0, np.pi, edge))) / 2
    trial = np.empty_like(a)
    for offset in range(0, duration, rate):
        section = slice(offset, offset + rate)
        trial[section] = np.rint(a[section] * 10 ** (-cut / 20))
    fade = 10 ** (-cut * ramp[:, None] / 20)
    trial[:edge] = np.rint(a[:edge] * fade)
    trial[-edge:] = np.rint(a[-edge:] * fade[::-1])
    new = _level(b) - _level(trial)
    if new >= 0 or new - old < 0.3:
        return []
    a[:] = trial
    return [
        {
            "kind": "repeated_passage",
            "start_frame": first,
            "end_frame": first + duration,
            "at_s": match["first_s"],
            "return_s": match["return_s"],
            **({"return_frame": second} if "first_frame" in match else {}),
            "duration_s": match["duration_s"],
            "before_db": round(old, 2),
            "after_db": round(new, 2),
            "maximum_cut_db": round(cut, 4),
        }
    ]
