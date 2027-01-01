"""Read-only comparison of a source mix and its intended same-length master."""
import math
import wave

import numpy as np

from bounce import digest
from engineering import loudness
from projects import media


def scan(path):
    with wave.open(str(path), "rb") as f:
        channels, width, rate, frames = f.getparams()[:4]
        if (width not in (2,3,4) or channels not in (1,2) or not 8000 <= rate <= 192000
                or not rate <= frames <= rate*1200):
            raise ValueError("Use mono/stereo integer PCM WAV, 16–32 bits, 1 s to 20 min")
        energy = np.zeros(channels)
        total = np.zeros(channels)
        cross = 0.
        full = offset = 0
        first = last = None
        gaps = []
        scale = 2**(8*width-1)
        while offset < frames:
            n = min(rate, frames-offset)
            raw = f.readframes(n)
            if len(raw) != n*width*channels:
                raise ValueError("Truncated WAV")
            if width == 3:
                octets = np.frombuffer(raw, np.uint8).reshape(-1,3).astype(np.int32)
                data = octets[:,0] + 256*octets[:,1] + 65536*(octets[:,2]^128) - scale
            else:
                data = np.frombuffer(raw, "<i"+str(width))
            full += int(np.count_nonzero((data == -scale) | (data == scale-1)))
            x = data.astype(float).reshape(n,channels)/scale
            total += x.sum(axis=0)
            energy += (x*x).sum(axis=0)
            if channels == 2:
                cross += float((x[:,0]*x[:,1]).sum())
            active = np.flatnonzero(np.max(abs(x),axis=1) > 0.0001) + offset
            if len(active):
                if first is None:
                    first = int(active[0])
                if last is not None:
                    active = np.insert(active,0,last)
                for i in np.flatnonzero(np.diff(active) > rate):
                    gaps.append(round(float(active[i]+1)/rate,3))
                last = int(active[-1])
            offset += n
    if first is None:
        raise ValueError("No signal above -80 dBFS")
    corr = None
    if channels == 2:
        variance = energy-total**2/frames
        if min(variance) > 1e-10:
            corr = float((cross-total[0]*total[1]/frames)/math.sqrt(variance[0]*variance[1]))
    return dict(sample_rate=rate,channels=channels,bits=width*8,seconds=frames/rate,
                full_scale_samples=full,dc_offset=(total/frames).tolist(),correlation=corr,
                silent_channel=bool(min(energy)==0),lead_seconds=first/rate,
                tail_seconds=(frames-last-1)/rate,gaps_seconds=gaps)


def release_check(source: str, candidate: str, target_lufs: float | None = None,
                  ceiling_dbtp: float = -1.0) -> dict:
    """Check a same-length WAV master against its premaster. Return technical evidence only.
    Optional LUFS target tolerance is 0.5 LU. Gaps use a -80 dBFS threshold for at least 1 s.
    """
    if not -12 <= ceiling_dbtp <= 0 or (target_lufs is not None and not -30 <= target_lufs <= -10):
        raise ValueError("Invalid delivery targets")
    paths = [media(source),media(candidate)]
    if any(p.suffix.lower() != ".wav" for p in paths) or paths[0].samefile(paths[1]):
        raise ValueError("Use separate PCM WAV files")
    hashes = [digest(p) for p in paths]
    a,b = [{**scan(p), **loudness(str(p))} for p in paths]
    if hashes != [digest(p) for p in paths]:
        raise ValueError("Audio changed during comparison")
    failures, review = [], []
    for key in ("sample_rate","channels"):
        if a[key] != b[key]:
            failures.append(key + " changed")
    if abs(a["seconds"]-b["seconds"]) > .01:
        failures.append("duration mismatch")
    if b["dbtp"] > ceiling_dbtp:
        failures.append("true peak above ceiling")
    if target_lufs is not None and abs(b["lufs"]-target_lufs) > .5:
        failures.append("loudness outside tolerance")
    if b["silent_channel"] and not a["silent_channel"]:
        failures.append("new silent channel")
    if hashes[0] == hashes[1]:
        review.append("identical files")
    if b["full_scale_samples"]:
        review.append("full-scale samples")
    if max(map(abs,b["dc_offset"])) > .005:
        review.append("DC offset above 0.5 percent")
    if b["correlation"] is not None and b["correlation"] < 0:
        review.append("negative stereo correlation, audition in mono")
    if b["lra"] + 3 < a["lra"]:
        review.append("loudness range reduced by more than 3 LU")
    for key in ("lead_seconds","tail_seconds"):
        if abs(b[key]-a[key]) > .25:
            review.append(key + " changed")
    if any(not any(abs(t-u)<.25 for u in a["gaps_seconds"]) for t in b["gaps_seconds"]):
        review.append("new internal quiet gap")
    return {"source":a,"candidate":b,"source_sha256":hashes[0],"candidate_sha256":hashes[1],
            "failures":failures,"review":review,"target_lufs":target_lufs,"ceiling_dbtp":ceiling_dbtp,
            "technical_status":"fail" if failures else "review" if review else "pass",
            "listening_required":True,"release_approved":False}
