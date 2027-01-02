"""Local, optional calibration from explicit comparisons of standard section dips."""

import json
from pathlib import Path

from jobs import (
    VERIFY_ERRORS,
    database,
    get,
    production_spec,
    review_result,
    studio_preferences,
)
from listening import replay_pair
from vocal_space import LIMIT


def _summarise(style, votes):
    counts = dict.fromkeys(("previous", "revision", "tie", "neither"), 0)
    seen = set()
    trials = []
    for trial, inputs, choice in votes:
        if not inputs or seen.intersection(inputs):
            continue
        seen.update(inputs)
        counts[choice] += 1
        trials.append(trial)
        if len(trials) == 12:
            break
    winner = next(
        (
            key
            for key in ("previous", "revision")
            if counts[key] >= 3 and counts[key] * 4 >= 3 * len(trials)
        ),
        None,
    )
    return {
        "style": style,
        "counts": counts,
        "trial_ids": trials,
        "preference": winner,
        "maximum_cut_db": LIMIT / 2 if winner == "previous" else LIMIT,
    }


def _eligible(row, style, exclude):
    evidence = json.loads(row["evidence"])
    jobs = evidence.get("revision_jobs")
    if not jobs:
        return
    with database() as db:
        child = get(db, jobs["second"])
    if child["state"] != "complete":
        return
    spec = production_spec(child)
    prefs = spec["preferences"]
    origin = prefs.get("stem_revision", {})
    review = origin.get("balance_review", {})
    if (
        not review.get("section_automation")
        or review.get("maximum_cut_db", LIMIT) != LIMIT
        or prefs.get("style", "").strip().casefold() != style
    ):
        return
    inputs = set(spec["stem_bundle"]["tracks"].values())
    if inputs.intersection(exclude):
        return
    result = review_result(child["id"])
    guard = result["revision_check"]
    if guard["keep_parent"] or guard["status"] != "pass":
        return
    parent = Path(result["report"]).parent / "Revision" / "Parent.wav"
    if (
        jobs["first"] != origin["parent_job"]
        or evidence["sources"] != [str(parent), guard["local_mix"]]
        or evidence["sha"]
        != [origin["parent_sha256"], guard["comparison"]["candidate_sha256"]]
        or not 0 < row["created"] <= row["decided"]
    ):
        raise ValueError("Changed stem trial context")
    replay_pair(evidence)
    with database() as db:
        current = db.execute(
            "SELECT * FROM listening WHERE id=?", (row["id"],)
        ).fetchone()
    if not current or dict(current) != dict(row):
        raise ValueError("Changed vote")
    choice = row["choice"]
    if choice in ("A", "B"):
        choice = ("previous", "revision")[evidence["order"][choice == "B"]]
    if choice not in ("previous", "revision", "tie", "neither"):
        raise ValueError("Invalid comparison choice")
    return row["id"], inputs, choice


def policy(style, exclude=()):
    style = style.strip().casefold()
    with database() as db:
        rows = db.execute("""SELECT * FROM listening WHERE choice IS NOT NULL AND instr(evidence,'"revision_jobs"')>0
                         ORDER BY decided DESC,rowid DESC""").fetchall()
    invalid = 0
    excluded = set(exclude)

    def votes():
        nonlocal invalid
        for row in rows:
            try:
                vote = _eligible(row, style, excluded)
                if vote:
                    excluded.update(vote[1])
                    yield vote
            except (*VERIFY_ERRORS, AttributeError):
                invalid += 1

    result = _summarise(style, votes())
    return {**result, "unverified": invalid}


def balance_preferences(style: str | None = None) -> dict:
    """Replay up to 12 distinct eligible standard section-automation comparisons for a style. Personal guidance only. No automatic votes or release approval."""
    return policy(studio_preferences().get("style", "") if style is None else style)
