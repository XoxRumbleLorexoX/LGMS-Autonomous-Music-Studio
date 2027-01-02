"""Independent technical checks for same-arrangement 24-bit level masters."""

import math
import wave

import numpy as np


def _samples(f, frames=None):
    raw = f.readframes(f.getframerate() if frames is None else frames)
    values = np.frombuffer(raw, dtype=np.uint8).reshape(-1, 3).astype(np.int32)
    pcm = values[:, 0] + 256 * values[:, 1] + 65536 * (values[:, 2] ^ 128) - 8388608
    return pcm.reshape(-1, f.getnchannels()).astype(float) / 8388608


def _power(x):
    return 10 * math.log10(max(1e-16, float(np.mean(x * x))))


def _mono_ratio(x):
    # Apply the numerical floor to the ratio. Flooring the numerator first
    # makes a perfect null appear to change when the stereo gain changes.
    stereo = float(np.mean(x * x))
    if not stereo:
        return 0.0
    mono = float(np.mean(np.square(x.mean(axis=1))))
    return 10 * math.log10(max(mono / stereo, 1e-12))


def _short_levels(x, hop):
    """Channel and mono powers in overlapping pairs of complete 10 ms bins."""
    n = len(x) // hop
    bins = x[: n * hop].reshape(n, hop, x.shape[1])
    channel = np.mean(bins * bins, axis=1)
    mono = np.mean(np.square(bins.mean(axis=2)), axis=1)
    return (channel[:-1] + channel[1:]) / 2, (mono[:-1] + mono[1:]) / 2


def _short_events(x, y, rate, offset, gain, last, events):
    hop = max(1, round(rate / 100))
    if len(x) < 2 * hop:
        return 0
    a, am = _short_levels(x, hop)
    b, bm = _short_levels(y, hop)

    def db(power):
        return 10 * np.log10(np.maximum(power, 1e-16))

    def record(mask, issue, ch, delta):
        key = issue, ch
        for i in np.flatnonzero(mask):
            start = offset + int(i) * hop
            stop = start + 2 * hop
            prior = last.get(key)
            if prior and start <= prior["end_frame"]:
                prior["end_frame"] = stop
                prior["end_second"] = round(stop / rate, 6)
                prior["affected_windows"] += 1
                prior["delta_db"] = min(prior["delta_db"], round(float(delta[i]), 2))
                continue
            event = {
                "issue": issue,
                "second": round(start / rate, 6),
                "end_second": round(stop / rate, 6),
                "start_frame": start,
                "end_frame": stop,
                "affected_windows": 1,
                "delta_db": round(float(delta[i]), 2),
            }
            if ch:
                event["channel"] = ch
            last[key] = event
            events.append(event)

    before = db(a)
    after = db(b) - gain
    for ch in range(x.shape[1]):
        record(
            (before[:, ch] > -45) & (after[:, ch] < -70),
            "brief channel dropout",
            ch + 1,
            after[:, ch] - before[:, ch],
        )
    if x.shape[1] == 2:
        old = db(a.mean(axis=1))
        new = db(b.mean(axis=1))
        old_fold = db(am) - old
        new_fold = db(bm) - new
        record(
            (old > -48) & (new - gain > -48) & (old_fold > -6) & (new_fold < -18),
            "brief mono cancellation",
            None,
            new_fold - old_fold,
        )
    return len(a) * hop


def compare_sections(source, candidate, gain, *, short_checks=False):
    """Compare one-second windows, optionally scanning overlapping 20 ms windows too."""
    issues = []
    with wave.open(str(source)) as a, wave.open(str(candidate)) as b:
        if a.getparams()[:3] != b.getparams()[:3] or a.getsampwidth() != 3:
            return [{"issue": "incompatible formats"}]
        last = {}
        carry = None
        offset = 0
        for second in range(math.ceil(a.getnframes() / a.getframerate())):
            x, y = _samples(a), _samples(b)
            count = min(len(x), len(y))
            if short_checks and count:
                u, v = x[:count], y[:count]
                if carry is not None:
                    u = np.concatenate((carry[0], u))
                    v = np.concatenate((carry[1], v))
                used = _short_events(u, v, a.getframerate(), offset, gain, last, issues)
                offset += used
                carry = u[used:].copy(), v[used:].copy()
            if count < a.getframerate() // 10:
                continue
            x, y = x[:count], y[:count]
            if _power(x) < -60:
                continue
            for ch in range(x.shape[1]):
                v, w = x[:, ch], y[:, ch]
                if _power(v) < -60:
                    continue
                delta = _power(w) - _power(v) - gain
                if abs(delta) > 4:
                    issues.append(
                        {
                            "second": second,
                            "channel": ch + 1,
                            "issue": "level shift",
                            "delta_db": round(delta, 2),
                        }
                    )
                if np.mean(v * w) < 0:
                    issues.append(
                        {
                            "second": second,
                            "channel": ch + 1,
                            "issue": "negative waveform correlation",
                        }
                    )
            if x.shape[1] == 2:
                before = _mono_ratio(x)
                after = _mono_ratio(y)
                if after < -6 and after < before - 3:
                    issues.append(
                        {
                            "second": second,
                            "issue": "mono cancellation",
                            "delta_db": round(after - before, 2),
                        }
                    )
    issues.sort(key=lambda event: event["second"])
    return issues


def _stereo_events(x, y, starts, sizes, offset, rate):
    """Check the spatial image of a level-only master. No stereo processing is expected."""
    def energy(v):
        return np.add.reduceat(v * v, starts) / sizes

    def image(z):
        left, right = z.T
        mid = (left + right) * 0.5
        side = (left - right) * 0.5
        total = energy(mid) + energy(side)
        floor = np.maximum(total, 1e-16)
        share = 10 * np.log10(np.maximum(energy(side) / floor, 1e-5))
        balance = 10 * np.log10(
            np.maximum(energy(right) / floor, 1e-4)
            / np.maximum(energy(left) / floor, 1e-4)
        )
        return mid, side, total, share, balance

    def correlation(a, b):
        cross = np.add.reduceat(a * b, starts) / sizes
        return np.clip(cross / np.sqrt(np.maximum(energy(a) * energy(b), 1e-32)), -1, 1)

    mid, side, power, share, balance = image(x)
    new_mid, new_side, new_power, new_share, new_balance = image(y)
    centre = correlation(mid, new_mid)
    direction = correlation(side, new_side)
    # Skip faint tails and windows without a recognisable shared centre.
    active = ((sizes >= rate * 0.01) & (np.minimum(power, new_power) > 1e-5)
              & (centre > 0.9) & (np.maximum(share, new_share) < -0.1))
    width_change = new_share - share
    shift = new_balance - balance
    checks = (
        ("stereo side reversal", (np.minimum(share, new_share) > -24) & (direction < -0.9)),
        ("stereo narrowing", (share > -20) & (width_change < -9)),
        ("stereo widening", (new_share > -20) & (width_change > 9)),
        ("stereo balance shift", np.abs(shift) > 4),
    )
    events = []
    for issue, mask in checks:
        edges = np.flatnonzero(np.diff(np.r_[False, active & mask, False].astype(int)))
        for first, stop in edges.reshape(-1, 2):
            start = int(offset + starts[first])
            end = int(offset + starts[stop - 1] + sizes[stop - 1])
            events.append({
                "issue": issue,
                "start_frame": start, "end_frame": end,
                "second": round(start / rate, 6), "end_second": round(end / rate, 6),
                "affected_windows": int(stop - first),
                "mid_correlation": round(float(centre[first]), 4),
                "side_correlation": round(float(direction[first]), 4),
                "side_share_change_db": round(float(width_change[first]), 2),
                "balance_change_db": round(float(shift[first]), 2),
            })
    return events


def inspect_transients(source, candidate, gain, *, stereo_checks=False):
    """Inspect short windows of a same-performance master after compensating for level.
    Do not run on deliberately rearranged versions or newly added instruments.
    """
    findings = []
    with wave.open(str(source)) as a, wave.open(str(candidate)) as b:
        if a.getparams()[:3] != b.getparams()[:3] or a.getsampwidth() != 3:
            return [{"issue": "incompatible formats"}]
        rate = a.getframerate()
        if a.getnframes() != b.getnframes():
            return [
                {
                    "issue": "master length changed",
                    "delta_frames": b.getnframes() - a.getnframes(),
                }
            ]
        hop = max(1, round(rate * 0.025))
        block = 40 * hop
        for offset in range(0, a.getnframes(), block):
            count = min(block, a.getnframes() - offset)
            x = _samples(a, count)
            y = _samples(b, count) * 10 ** (-gain / 20)
            if len(x) != count or len(y) != count:
                raise ValueError("Truncated master")
            starts = np.arange(0, count, hop)
            sizes = np.diff(np.append(starts, count))[:, None]

            if stereo_checks and a.getnchannels() == 2:
                findings.extend(_stereo_events(x, y, starts, sizes[:, 0], offset, rate))

            def measure(z, starts=starts, sizes=sizes):
                rms = 10 * np.log10(
                    np.maximum(np.add.reduceat(z * z, starts, axis=0) / sizes, 1e-16)
                )
                peak = 20 * np.log10(
                    np.maximum(np.maximum.reduceat(abs(z), starts, axis=0), 1e-8)
                )
                return rms, peak

            before, peak = measure(x)
            after, new_peak = measure(y)
            cross = np.add.reduceat(x * y, starts, axis=0)
            checks = (
                ("dropout", (before > -55) & (after < before - 12)),
                ("new signal in quiet passage", (before < -72) & (after > -54)),
                (
                    "short polarity reversal",
                    (before > -55) & (after > -55) & (cross < 0),
                ),
                (
                    "transient loss",
                    (peak > -30)
                    & (peak - before > 10)
                    & (new_peak - after < peak - before - 5)
                    & (new_peak < peak - 5),
                ),
                ("new peak", (new_peak > -18) & (new_peak > peak + 8)),
            )
            for issue, mask in checks:
                for ch in range(a.getnchannels()):
                    hits = np.flatnonzero(mask[:, ch])
                    if len(hits):
                        i = hits[0]
                        findings.append(
                            {
                                "issue": issue,
                                "channel": ch + 1,
                                "second": round(float(offset + starts[i]) / rate, 5),
                                "affected_windows": len(hits),
                                "delta_db": round(
                                    float(after[i, ch] - before[i, ch]), 2
                                ),
                                "peak_delta_db": round(
                                    float(new_peak[i, ch] - peak[i, ch]), 2
                                ),
                            }
                        )
    return findings


def evaluate(source, candidate, report):
    a, b = report["source"], report["candidate"]
    target = report["target_lufs"]
    ceiling = report["ceiling_dbtp"]
    issues = compare_sections(
        source, candidate, b["lufs"] - a["lufs"], short_checks=True
    )
    issues.extend(inspect_transients(source, candidate, b["lufs"] - a["lufs"], stereo_checks=True))
    issues.sort(key=lambda event: event.get("second", -1))
    reasons = list(report["failures"]) + list(report["review"])
    if issues:
        reasons.append("local signal changes need listening")
    if abs(a["lufs"] - target) <= 0.5 and a["dbtp"] <= ceiling:
        reasons.append("source already meets loudness and peak limits")
    if b["lra"] < a["lra"] - 2:
        reasons.append("more than 2 LU of loudness range lost")
    if b["silent_channel"]:
        reasons.append("silent channel")
    return {
        "promote": not reasons,
        "reasons": reasons,
        "events": issues[:100],
        "event_count": len(issues),
        "listening_required": True,
    }
