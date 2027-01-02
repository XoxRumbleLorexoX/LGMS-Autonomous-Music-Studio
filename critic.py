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


def compare_sections(source, candidate, gain):
    """Check one-second windows after accounting for overall level difference."""
    issues = []
    with wave.open(str(source)) as a, wave.open(str(candidate)) as b:
        if a.getparams()[:3] != b.getparams()[:3] or a.getsampwidth() != 3:
            return [{"issue": "incompatible formats"}]
        for second in range(math.ceil(a.getnframes() / a.getframerate())):
            x, y = _samples(a), _samples(b)
            count = min(len(x), len(y))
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
                before = _power(x.mean(axis=1)) - _power(x)
                after = _power(y.mean(axis=1)) - _power(y)
                if after < -6 and after < before - 3:
                    issues.append(
                        {
                            "second": second,
                            "issue": "mono cancellation",
                            "delta_db": round(after - before, 2),
                        }
                    )
    return issues


def inspect_transients(source, candidate, gain):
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
    issues = compare_sections(source, candidate, b["lufs"] - a["lufs"])
    issues.extend(inspect_transients(source, candidate, b["lufs"] - a["lufs"]))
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
