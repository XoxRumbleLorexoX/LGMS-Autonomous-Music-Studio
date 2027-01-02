"""Personal dry/room preference for one exact setting and listening context."""

import hashlib
import json
import time

from bounce import digest
from engineering import pcm
from jobs import VERIFY_ERRORS, database, studio_preferences
from listening import _PERSONAL_ROWS, _vote_hash, replay_pair
from projects import media
from room import validate_room


def _identity(path):
    # Avoid counting a renamed take or a conversion between integer PCM depths.
    rate, samples = pcm(media(path))
    h = hashlib.sha256(f"{rate}:{samples.shape}".encode())
    h.update(samples.astype("<f4", copy=False))
    return h.digest()


def _settings(info):
    effect = info["effect"]
    return {
        "with_backing": info["backing"] is not None,
        "impulse_sha256": effect["impulse_sha256"],
        "decay_s": effect["synthetic_decay_s"],
        "predelay_ms": info["predelay_ms"],
        "return_db": effect["return_db"],
    }


def _verified(row, evidence, info):
    if (
        row["receipt"] != _vote_hash(row)
        or not 0 < row["created"] <= row["decided"] <= time.time()
        or row["choice"] not in ("A", "B", "tie", "neither")
    ):
        raise ValueError("Invalid personal room decision")
    effect = info["effect"]
    files = info["files"]
    if (
        files[info["source"]] != effect["source_sha256"]
        or files[effect["output"]] != effect["sha256"]
        or (info["backing"] is not None and info["backing"] not in files)
        or (files[info["impulse"]] if info["impulse"] is not None else None)
        != effect["impulse_sha256"]
    ):
        raise ValueError("Changed room context")
    identities = set()
    for path in (info["source"], info["backing"]):
        if path is not None:
            if digest(media(path)) != files[path]:
                raise ValueError("Room input changed")
            identities.add(_identity(path))
    decoded = replay_pair(evidence)
    with database() as db:
        current = db.execute(_PERSONAL_ROWS + " WHERE l.id=?", (row["id"],)).fetchone()
    if not current or dict(current) != dict(row):
        raise ValueError("Room decision changed during replay")
    choice = row["choice"]
    if choice in ("A", "B"):
        choice = ("dry", "room")[evidence["order"][choice == "B"]]
    return identities.union(decoded), choice


def room_preferences(
    style: str | None = None,
    with_backing: bool = False,
    impulse: str | None = None,
    decay_s: float = 1.2,
    predelay_ms: float = 18,
    return_db: float = -16,
) -> dict:
    """Replay up to 12 distinct personal room votes for this setting. Specify with_backing
    for take-plus-backing trials. This reports a recommendation only, never a release vote."""
    return _policy(style, with_backing, impulse, decay_s, predelay_ms, return_db)


def _policy(style, with_backing, impulse, decay_s, predelay_ms, return_db, exclude=()):
    validate_room(impulse, decay_s, predelay_ms, return_db)
    if style is None:
        style = studio_preferences().get("style", "")
    style = style.strip().casefold()
    settings = {
        "with_backing": with_backing,
        "impulse_sha256": digest(media(impulse)) if impulse is not None else None,
        "decay_s": None if impulse is not None else decay_s,
        "predelay_ms": predelay_ms,
        "return_db": return_db,
    }
    with database() as db:
        rows = db.execute(
            _PERSONAL_ROWS
            + """
            WHERE l.choice IS NOT NULL AND instr(l.evidence,'"room_trial"')>0
            ORDER BY l.decided DESC,l.rowid DESC"""
        ).fetchall()
    counts = dict.fromkeys(("dry", "room", "tie", "neither"), 0)
    trials = []
    seen = set(exclude)
    invalid = repeated = legacy = 0
    for row in rows:
        try:
            evidence = json.loads(row["evidence"])
            info = evidence["room_trial"]
            if "style" not in info or "predelay_ms" not in info:
                legacy += 1
                continue
            if info["style"] != style or _settings(info) != settings:
                continue
            identities, choice = _verified(row, evidence, info)
            if seen.intersection(identities):
                repeated += 1
                continue
            seen.update(identities)
            counts[choice] += 1
            trials.append(row["id"])
            if len(trials) == 12:
                break
        except (*VERIFY_ERRORS, AttributeError):
            invalid += 1
    winner = next(
        (
            key
            for key in ("dry", "room")
            if counts[key] >= 3 and counts[key] * 4 >= 3 * len(trials)
        ),
        None,
    )
    return {
        "style": style,
        "settings": settings,
        "counts": counts,
        "trial_ids": trials,
        "recommendation": winner,
        "repeated": repeated,
        "unverified": invalid,
        "legacy_unscoped": legacy,
        "release_approved": False,
    }
