"""Independent technical checks for same-arrangement 24-bit level masters."""

import math
import wave

import numpy as np


def _samples(f):
    raw = f.readframes(f.getframerate())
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


def evaluate(source, candidate, report):
    a, b = report["source"], report["candidate"]
    target = report["target_lufs"]
    ceiling = report["ceiling_dbtp"]
    issues = compare_sections(source, candidate, b["lufs"] - a["lufs"])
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
