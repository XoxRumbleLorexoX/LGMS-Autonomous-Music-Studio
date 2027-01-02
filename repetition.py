"""Find level differences between aligned copies, without assigning musical labels."""

import numpy as np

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


def soften_first(x, rate, record):
    """Audition a softer first occurrence. Never boost the later passage."""
    options = [
        m for m in record.get("repeated_passages", []) if m["return_change_db"] <= -2.5
    ]
    if not options:
        return []
    match = min(options, key=lambda m: m["return_change_db"])
    first, second, duration = (
        round(match[key] * 2) * rate // 2
        for key in ("first_s", "return_s", "duration_s")
    )
    if not (
        duration >= rate * 4
        and 0 <= first <= second - duration
        and second + duration <= len(x)
    ):
        raise ValueError("Invalid repeated passage bounds")
    a = x[first : first + duration]
    b = x[second : second + duration]
    old = _level(b) - _level(a)
    if old > -2.25 or any(
        _score(a[i : i + rate], b[i : i + rate]) < 0.97
        for i in range(0, duration, rate)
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
            "duration_s": match["duration_s"],
            "before_db": round(old, 2),
            "after_db": round(new, 2),
            "maximum_cut_db": round(cut, 4),
        }
    ]
