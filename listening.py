"""Level-matched blind comparison with one persistent listener choice per pair."""

import json
import secrets
import shutil
import tempfile
import time
import uuid
from pathlib import Path

from bounce import digest, inspect_audio, standard_pcm
from engineering import loudness
from jobs import database
from projects import media
from review import matched_previews


def blind_compare(first: str, second: str) -> dict:
    """Create anonymised A and B from two aligned local exports. Only a listener may choose.
    Open Listen.html locally. Keep both originals in place until the choice is recorded.
    """
    sources = [media(first), media(second)]
    if sources[0].samefile(sources[1]):
        raise ValueError("Choose two separate exports")
    hashes = [digest(p) for p in sources]
    if hashes[0] == hashes[1]:
        raise ValueError("Files are identical")
    specs = [inspect_audio(p) for p in sources]
    if any(specs[0][k] != specs[1][k] for k in ("rate", "channels", "frames")):
        raise ValueError(
            "Match start, duration, rate and channel count before listening"
        )
    root = media(".")
    if shutil.disk_usage(root).free < specs[0]["frames"] * specs[0]["channels"] * 3 * 7:
        raise ValueError("Insufficient space for matched previews")
    folder = Path(tempfile.mkdtemp(prefix="LGMS-Listen-", dir=root))
    trial = uuid.uuid4().hex
    order = [0, 1] if secrets.randbelow(2) == 0 else [1, 0]
    try:
        with tempfile.TemporaryDirectory(dir=folder) as tmp:
            pcm = [Path(tmp) / f"{i}.wav" for i in order]
            for i in range(2):
                standard_pcm(sources[order[i]], pcm[i], specs[order[i]])
            if digest(pcm[0]) == digest(pcm[1]):
                raise ValueError("Decoded audio is identical")
            meters = [loudness(str(p)) for p in pcm]
            levels = matched_previews(folder, *pcm, meters, lambda stage: None)
        if levels["A"]["sha256"] == levels["B"]["sha256"]:
            raise ValueError("No difference remains after matching")
        if hashes != [digest(p) for p in sources]:
            raise ValueError("An original changed during comparison")
        player = folder / "Listen.html"
        shutil.copyfile(Path(__file__).with_name("listen.html"), player)
        evidence = {
            "folder": str(folder),
            "sources": list(map(str, sources)),
            "sha": hashes,
            "order": order,
            "levels": levels,
            "before": meters,
        }
        with database() as db:
            db.execute(
                "INSERT INTO listening(id,evidence,created) VALUES(?,?,?)",
                (trial, json.dumps(evidence, allow_nan=False), time.time()),
            )
        return {
            "trial": trial,
            "player": str(player),
            "matched_within_lu": 0.2,
            "duration_seconds": specs[0]["frames"] / specs[0]["rate"],
            "choices": ["A", "B", "tie", "neither"],
        }
    except BaseException:
        shutil.rmtree(folder, ignore_errors=True)
        raise


def _summary(row):
    evidence = json.loads(row["evidence"])
    data = {
        "trial": row["id"],
        "choice": row["choice"],
        "player": str(Path(evidence["folder"]) / "Listen.html"),
    }
    if row["choice"] is not None:
        mapping = {
            label: ("first", "second")[index]
            for label, index in zip(("A", "B"), evidence["order"])
        }
        data.update(
            mapping=mapping,
            preferred=mapping.get(row["choice"], row["choice"]),
            reason=row["reason"],
            release_approved=False,
            original_levels=dict(zip(("A", "B"), evidence["before"])),
            matched_levels=evidence["levels"],
        )
    return data


def blind_choice(trial: str, choice: str, reason: str = "") -> dict:
    """Record the human listener's explicit A, B, tie or neither once. Never infer a vote from meters."""
    if choice not in ("A", "B", "tie", "neither") or len(reason) > 500:
        raise ValueError("Use A, B, tie or neither and a short comment")
    with database() as db:
        row = db.execute("SELECT * FROM listening WHERE id=?", (trial,)).fetchone()
    if not row or row["choice"] is not None:
        raise ValueError("Unknown or already answered trial")
    evidence = json.loads(row["evidence"])
    for src, sha in zip(evidence["sources"], evidence["sha"]):
        if digest(media(src)) != sha:
            raise ValueError("An original changed")
    for label in ("A", "B"):
        path = media(Path(evidence["folder"]) / (label + ".wav"))
        if digest(path) != evidence["levels"][label]["sha256"]:
            raise ValueError("Preview changed")
    with database() as db:
        count = db.execute(
            "UPDATE listening SET choice=?,reason=?,decided=? WHERE id=? AND choice IS NULL",
            (choice, reason.strip(), time.time(), trial),
        ).rowcount
        if count != 1:
            raise ValueError("Choice already recorded")
        return _summary(
            db.execute("SELECT * FROM listening WHERE id=?", (trial,)).fetchone()
        )


def listening_history(limit: int = 10) -> list[dict]:
    """Read local listening decisions. Pending trials omit source identities and measurements."""
    if not 1 <= limit <= 50:
        raise ValueError("Limit must be 1 to 50")
    with database() as db:
        return [
            _summary(row)
            for row in db.execute(
                "SELECT * FROM listening ORDER BY created DESC LIMIT ?", (limit,)
            )
        ]
