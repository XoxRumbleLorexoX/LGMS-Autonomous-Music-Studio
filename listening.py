"""Level-matched blind comparison with one persistent listener choice per pair."""

import hashlib
import json
import secrets
import shutil
import tempfile
import time
import uuid
from pathlib import Path

from bounce import digest, inspect_audio, standard_pcm
from engineering import loudness
from jobs import (
    VERIFY_ERRORS,
    database,
    folder,
    get,
    production_spec,
    review_dir,
    studio_preferences,
    verify_output,
)
from projects import media
from review import matched_previews


def blind_compare(first: str, second: str) -> dict:
    """Create anonymised A and B from two aligned local exports. Only a listener may choose.
    Open Listen.html locally. Keep both originals in place until the choice is recorded.
    """
    return _compare(first, second)


def mastering_comparison(job: str = "", attempt: int = 1, export_request_id: str = "") -> dict:
    """Randomise a premaster and attempt 1 or 2 from a completed job or a verified direct project review.
    Held attempts can be heard. Only technically selected dynamics trials inform personal preferences.
    """
    if type(attempt) is not int or attempt not in (1, 2):
        raise ValueError("Choose attempt 1 or 2")
    if bool(job) == bool(export_request_id):
        raise ValueError("Choose one job or one direct master request")
    if export_request_id:
        from export_requests import export_request_status

        status = export_request_status(export_request_id)
        if (status.get("tool") not in ("export_master", "project_audition", "project_production_pass")
                or not status["evidence_intact"]
                or status["stage"] not in ("held", "finished", "review_saved", "audio_saved")):
            raise ValueError("Choose a verified direct master review")
        # A production also archives a second Review.json inside the delivery.
        # Use only the original audition that was pinned before production.
        session = Path(status["working"]).parent
        records = [Path(p) for p in status["files"] if Path(p).name == "Review.json"
                   and (status["tool"] == "export_master" or Path(p).parent.parent == session)]
        if len(records) != 1:
            raise ValueError("No unique saved master review")
        root = records[0].parent
        pinned = status["files"][str(records[0])]
        review = {}
        prefs = studio_preferences()
    else:
        with database() as db:
            row = get(db, job)
        if row["state"] != "complete":
            raise ValueError("Choose a completed job")
        root = review_dir(row)
        review = {}
        verify_output(row, verified_review=review)
        pinned = None
        spec = production_spec(row)
        prefs = spec["preferences"] if spec else studio_preferences()
    manifest = media(root / "Review.json")
    raw = manifest.read_bytes()
    sha = hashlib.sha256(raw).hexdigest()
    if (pinned and sha != pinned) or (not pinned and json.loads(raw) != review):
        raise ValueError("Mastering review changed")
    review = json.loads(raw)
    trials = review.get("trials", [])
    if "stop_reason" not in review or attempt > len(trials):
        raise ValueError("No verified render for this attempt")
    trial = trials[attempt - 1]
    if not trial["passes"]:
        raise ValueError("Source retained without a render")
    expected = [review["source_sha256"], trial["sha256"]]
    method = trial["method"]
    processor = "loudnorm" if method == "corrected loudnorm" else method
    if export_request_id and "mastering_preferences" in review:
        prefs = review["mastering_preferences"]
    technical_pass = (trial["promote"] is True and review["technical_status"] == "pass"
                      and review["selected_file"] == "Candidate.wav")
    # A personal hold alone is reversible through new genuine listening feedback.
    personal_only = (trial.get("technical_pass") is True and review.get("personal_hold") is True
                     and review["technical_status"] == "review" and not review["failures"]
                     and not trial["event_count"] and review["selected_file"] == "Premaster.wav")
    context = {
        "style": prefs.get("style", "").strip().casefold(),
        "processor": processor, "method": method, "attempt": attempt,
        "manifest": str(manifest), "manifest_sha256": sha,
        "inputs": [expected[0]], "expected": expected,
        "eligible": (processor in ("linked peaks", "loudnorm")
                     and attempt == len(trials) and (technical_pass or personal_only)),
    }
    return _compare(
        root / "Premaster.wav",
        root / ("Candidate.wav" if attempt == len(trials) else "Earlier.wav"),
        mixer_hashes=expected, mastering_trial=context,
    )


def mixer_comparison(job: str) -> dict:
    """Blindly compare an arrangement or mixer baseline with its final mastering selection. No vote is inferred."""
    with database() as db:
        row = get(db, job)
    spec = production_spec(row)
    if (
        row["state"] != "complete"
        or not spec
        or not (spec.get("mixer") or spec.get("arrangement"))
    ):
        raise ValueError(
            "Choose a completed project_mix_pass or project_arrangement_pass job"
        )
    details = {}
    verify_output(row, details)
    comparison = details["whole_mix"]
    selected = folder(row) / "Review"
    review = json.loads((selected / "Review.json").read_text())
    name = review["selected_file"]
    if name not in ("Candidate.wav", "Premaster.wav"):
        raise ValueError("Invalid mixer review selection")
    return _compare(
        spec["paths"]["baseline"],
        selected / name,
        mixer_hashes=[spec["hashes"]["baseline"], comparison["candidate_sha256"]],
    )


def vocal_edit_comparison(job: str, edit: str) -> dict:
    """Randomise a completed job's pitch, timing or synthetic harmony alternative against the original lead with the same dry backing. No automatic vote."""
    from vocal_context import KINDS

    if edit not in KINDS and edit != "harmony":
        raise ValueError("Choose pitch or timing, or a harmony preview")
    with database() as db:
        row = get(db, job)
    spec = production_spec(row)
    if row["state"] != "complete" or not spec or spec.get("report_version", 0) < 9:
        raise ValueError("Choose a completed production with vocal comparisons")
    details = {}
    verify_output(row, details)
    if edit == "harmony":
        item = details.get("harmony_preview", {})
        if item.get("status") != "preview":
            raise ValueError("No verified harmony preview")
        root = folder(row) / "Harmony"
        hashes = item["sha256"]
        return _compare(
            root / "Balance.wav",
            root / "Layered.wav",
            mixer_hashes=[hashes["Balance.wav"], hashes["Layered.wav"]],
            vocal_edit={
                "job": job,
                "edit": edit,
                "midi": str(root / "Harmony.mid"),
                "midi_sha256": hashes["Harmony.mid"],
                "direction": item["direction"],
            },
        )
    ctx = details.get(edit + "_preview", {}).get("context", {})
    if ctx.get("status") != "preview":
        raise ValueError("No verified comparison for this edit")
    root = folder(row) / KINDS[edit] / "Context"
    return _compare(
        root / "A.wav",
        root / "B.wav",
        mixer_hashes=[ctx["previews"][label]["sha256"] for label in "AB"],
        vocal_edit={
            "job": job,
            "edit": edit,
            "alternative_sha256": ctx["alternative_sha256"],
        },
    )


def _pair_specs(sources):
    specs = [inspect_audio(p) for p in sources]
    if any(specs[0][k] != specs[1][k] for k in ("rate", "channels", "frames")):
        raise ValueError(
            "Match start, duration, rate and channel count before listening"
        )
    root = media(".")
    if shutil.disk_usage(root).free < specs[0]["frames"] * specs[0]["channels"] * 3 * 7:
        raise ValueError("Insufficient space for matched previews")
    return root, specs


def _render_pair(folder, sources, specs, order):
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        pcm = [Path(tmp) / f"{i}.wav" for i in order]
        for i in range(2):
            standard_pcm(sources[order[i]], pcm[i], specs[order[i]])
        decoded = [digest(path) for path in pcm]
        if decoded[0] == decoded[1]:
            raise ValueError("Decoded audio is identical")
        meters = [loudness(str(p)) for p in pcm]
        levels = matched_previews(folder, *pcm, meters, lambda stage: None)
    if levels["A"]["sha256"] == levels["B"]["sha256"]:
        raise ValueError("No difference remains after matching")
    return meters, levels, [decoded[order.index(i)] for i in range(2)]


def replay_pair(evidence):
    """Rebuild the exact anonymous previews locally before counting a real vote."""
    _verify_listening_files(evidence)
    sources = [media(s) for s in evidence["sources"]]
    root, specs = _pair_specs(sources)
    with tempfile.TemporaryDirectory(dir=root, prefix="LGMS-Replay-") as tmp:
        meters, levels, decoded = _render_pair(
            Path(tmp), sources, specs, evidence["order"]
        )
    if meters != evidence["before"] or levels != evidence["levels"]:
        raise ValueError("Blind comparison could not be reproduced")
    _verify_listening_files(evidence)
    return decoded


def _compare(
    first,
    second,
    context=None,
    *,
    mixer_hashes=None,
    arrangement=None,
    vocal_edit=None,
    revision_jobs=None,
    transition_job=None,
    room_trial=None,
    mastering_trial=None,
):
    sources = [media(first), media(second)]
    if sources[0].samefile(sources[1]):
        raise ValueError("Choose two separate exports")
    hashes = [digest(p) for p in sources]
    if arrangement and arrangement["expected"] != hashes:
        raise ValueError("Arrangement audio changed")
    if mixer_hashes is not None and hashes != mixer_hashes:
        raise ValueError("Mixer exports changed before comparison")
    if context and context["expected"] != hashes:
        raise ValueError("The verified vocal mixes changed")
    if hashes[0] == hashes[1]:
        raise ValueError("Files are identical")
    root, specs = _pair_specs(sources)
    folder = Path(tempfile.mkdtemp(prefix="LGMS-Listen-", dir=root))
    trial = uuid.uuid4().hex
    order = [0, 1] if secrets.randbelow(2) == 0 else [1, 0]
    try:
        meters, levels, _ = _render_pair(folder, sources, specs, order)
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
            "player_sha256": digest(player),
        }
        if mastering_trial:
            evidence["mastering_trial"] = mastering_trial
            _verify_listening_files(evidence)
        if room_trial:
            evidence["room_trial"] = room_trial
            _verify_listening_files(evidence)
        if transition_job:
            evidence["transition_job"] = transition_job
        if revision_jobs:
            evidence["revision_jobs"] = revision_jobs
        if vocal_edit:
            evidence["vocal_edit"] = vocal_edit
        if arrangement:
            evidence["arrangement_trial"] = arrangement
        if context:
            evidence["vocal_trial"] = context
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
    if (
        "arrangement_trial" in evidence
        or evidence.get("vocal_edit", {}).get("edit") == "harmony"
    ):
        data["synthetic_guide"] = True
    if row["choice"] is not None:
        mapping = {
            label: ("first", "second")[index]
            for label, index in zip(("A", "B"), evidence["order"])
        }
        if "arrangement_trial" in evidence:
            pair = evidence["arrangement_trial"]["pair"]
            data["arrangement_choice"] = dict(
                zip(("first", "second"), pair, strict=True)
            ).get(mapping.get(row["choice"]), row["choice"])
        if "mastering_trial" in evidence:
            master = evidence["mastering_trial"]
            data["mastering_choice"] = {"first": "premaster", "second": "render"}.get(
                mapping.get(row["choice"]), row["choice"]
            )
            data["mastering_method"] = master["method"]
            data["learning_eligible"] = master["eligible"]
        if "room_trial" in evidence:
            room = evidence["room_trial"]
            data["room_choice"] = {"first": "dry", "second": "room"}.get(
                mapping.get(row["choice"]), row["choice"]
            )
            data["room_render"] = {
                **room["effect"],
                "bus_trim_db": room["bus_trim_db"],
                "dry_mix": evidence["sources"][0],
                "room_mix": evidence["sources"][1],
                "source": room["source"],
                "backing": room["backing"],
                "impulse": room["impulse"],
            }
        if "transition_job" in evidence:
            data["parent_job"] = evidence["transition_job"]
            data["transition_choice"] = {"first": "original", "second": "adjusted"}.get(
                mapping.get(row["choice"]), row["choice"]
            )
        if "revision_jobs" in evidence:
            data["preferred_job"] = evidence["revision_jobs"].get(
                mapping.get(row["choice"])
            )
        if "vocal_edit" in evidence:
            info = evidence["vocal_edit"]
            data["parent_job"] = info["job"]
            if info["edit"] == "harmony":
                data["harmony_direction"] = info["direction"]
            data["vocal_choice"] = {"first": "original", "second": info["edit"]}.get(
                mapping.get(row["choice"]), row["choice"]
            )
        if "vocal_trial" in evidence:
            data["processor"] = evidence["vocal_trial"].get("processor", "broadband")
            data["vocal_chain"] = {"first": "dry", "second": "adaptive"}.get(
                mapping.get(row["choice"]), row["choice"]
            )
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
    replay_pair(evidence)
    return _record_choice(trial, choice, reason, row["evidence"])


def _verify_listening_files(evidence):
    order = evidence["order"]
    if (
        order not in ([0, 1], [1, 0])
        or any(type(i) is not int for i in order)
        or len(evidence["sources"]) != 2
        or len(evidence["sha"]) != 2
        or evidence["sha"][0] == evidence["sha"][1]
    ):
        raise ValueError("Invalid blind comparison order or sources")
    levels = evidence["levels"]
    if (
        levels["A"]["sha256"] == levels["B"]["sha256"]
        or not abs(levels["A"]["lufs"] - levels["B"]["lufs"]) <= 0.2
    ):
        raise ValueError("Invalid blind preview levels")
    if "player_sha256" in evidence:
        player = media(Path(evidence["folder"]) / "Listen.html")
        if digest(player) != evidence["player_sha256"]:
            raise ValueError("Blind player changed")
    if master := evidence.get("mastering_trial"):
        if (digest(media(master["manifest"])) != master["manifest_sha256"]
                or master["expected"] != evidence["sha"]):
            raise ValueError("Mastering record changed")
    for path, expected in evidence.get("room_trial", {}).get("files", {}).items():
        if digest(media(path)) != expected:
            raise ValueError("Room input or return changed")
    edit = evidence.get("vocal_edit", {})
    if (
        edit.get("edit") == "harmony"
        and digest(media(edit["midi"])) != edit["midi_sha256"]
    ):
        raise ValueError("Harmony MIDI changed")
    for path, sha in evidence.get("arrangement_trial", {}).get("midi", {}).items():
        if digest(media(path)) != sha:
            raise ValueError("Arrangement MIDI changed")
    for src, sha in zip(evidence["sources"], evidence["sha"]):
        if digest(media(src)) != sha:
            raise ValueError("An original changed")
    for label in ("A", "B"):
        path = media(Path(evidence["folder"]) / (label + ".wav"))
        if digest(path) != evidence["levels"][label]["sha256"]:
            raise ValueError("Preview changed")


def _vote_hash(row):
    fields = {
        k: row[k] for k in ("id", "evidence", "created", "choice", "reason", "decided")
    }
    return hashlib.sha256(
        json.dumps(fields, sort_keys=True, allow_nan=False).encode()
    ).hexdigest()


def _record_choice(trial, choice, reason, verified):
    with database() as db:
        count = db.execute(
            "UPDATE listening SET choice=?,reason=?,decided=? WHERE id=? AND choice IS NULL AND evidence=?",
            (choice, reason.strip(), time.time(), trial, verified),
        ).rowcount
        if count != 1:
            raise ValueError("Choice already recorded or trial changed")
        row = db.execute("SELECT * FROM listening WHERE id=?", (trial,)).fetchone()
        evidence = json.loads(verified)
        if (
            "vocal_trial" in evidence
            or "arrangement_trial" in evidence
            or "transition_job" in evidence
            or "room_trial" in evidence
            or "mastering_trial" in evidence
        ):
            db.execute(
                "INSERT INTO preference_receipts VALUES(?,?)", (trial, _vote_hash(row))
            )
        return _summary(row)


def enqueue_vocal_choice(trial: str) -> dict:
    """On request, queue a separate mix only for a listener-selected pitch or timing alternative. Does not grant release approval."""
    from jobs import _enqueue_vocal_revision
    from revision_guard import parent_files
    from vocal_context import KINDS

    with database() as db:
        vote = db.execute("SELECT * FROM listening WHERE id=?", (trial,)).fetchone()
        if not vote or vote["choice"] not in ("A", "B"):
            raise ValueError("Requires an explicit listener choice of A or B")
        evidence = json.loads(vote["evidence"])
        info = evidence.get("vocal_edit", {})
        edit = info.get("edit")
        if edit not in KINDS or evidence["order"] not in ([0, 1], [1, 0]):
            raise ValueError("Choose a vocal edit comparison")
        if _summary(vote)["preferred"] != "second":
            raise ValueError("The listener preferred the original vocal")
        row = get(db, info["job"])
    if row["state"] != "complete":
        raise ValueError("Parent production is incomplete")
    replay_pair(evidence)
    details = {}
    verify_output(row, details)
    preview = details.get(edit + "_preview", {})
    ctx = preview.get("context", {})
    root = folder(row) / KINDS[edit]
    if (
        ctx.get("status") != "preview"
        or preview["alternative_sha256"] != info["alternative_sha256"]
        or evidence["sha"] != [ctx["previews"][label]["sha256"] for label in "AB"]
        or evidence["sources"]
        != [str(root / "Context" / (label + ".wav")) for label in "AB"]
    ):
        raise ValueError("Vocal edit differs from the auditioned pair")
    origin = {
        "parent_job": row["id"],
        "parent_mix": details["retained"],
        "parent_sha256": details["whole_mix"][
            "source_sha256"
            if details["whole_mix"]["technical_status"] != "pass"
            else "candidate_sha256"
        ],
        "trial": trial,
        "edit": edit,
        "choice": vote["choice"],
        "decided": vote["decided"],
        "alternative_sha256": preview["alternative_sha256"],
    }
    receipt = details.get("delivery", {})
    if receipt.get("stem_session"):
        origin.update(parent_files(folder(row), receipt))
    return _enqueue_vocal_revision(row, root / "Alternative.wav", origin, dict(vote))


def _transition_input(job):
    with database() as db:
        row = get(db, job)
    spec = production_spec(row)
    if (
        row["state"] != "complete"
        or not spec
        or spec.get("report_version", 0) < 14
        or spec.get("stem_bundle")
        or spec["preferences"].get("vocal_revision")
    ):
        raise ValueError("Choose a completed WAV production with a transition preview")
    details = {}
    verify_output(row, details)
    return row, spec, details


def _transition_pair(row, details):
    item = details.get("transition_preview") or {}
    if item.get("status") != "preview" or not details.get("delivery"):
        raise ValueError("No verified transition preview")
    root = folder(row)
    return [root / "Inputs/source.wav", root / "Transition/Alternative.wav"], [
        item["source_sha256"],
        item["alternative_sha256"],
    ]


def transition_comparison(job: str) -> dict:
    """Blindly compare an original WAV mix or backing with its optional automation. On a finished transition revision, compare the previous and proposed full mixes. No inferred vote."""
    row, _, details = _transition_input(job)
    if origin := details.get("transition_revision"):
        guard = details["revision_check"]
        return _compare(
            folder(row) / "Revision/Parent.wav",
            guard["local_mix"],
            mixer_hashes=[
                origin["parent_sha256"],
                guard["comparison"]["candidate_sha256"],
            ],
            revision_jobs={"first": origin["parent_job"], "second": job},
        )
    sources, hashes = _transition_pair(row, details)
    return _compare(*sources, mixer_hashes=hashes, transition_job=job)


def enqueue_transition_choice(trial: str) -> dict:
    """Queue a separate guarded mix only for an explicit human preference for the transition edit. Reuse aligned lead and reference inputs. No publication or release approval."""
    from jobs import _enqueue_transition_revision
    from revision_guard import parent_files

    with database() as db:
        vote = db.execute("SELECT * FROM listening WHERE id=?", (trial,)).fetchone()
        pin = db.execute(
            "SELECT sha FROM preference_receipts WHERE trial=?", (trial,)
        ).fetchone()
    if not vote or vote["choice"] not in ("A", "B"):
        raise ValueError("Requires an explicit listener choice of A or B")
    evidence = json.loads(vote["evidence"])
    if not evidence.get("transition_job") or not pin or pin[0] != _vote_hash(vote):
        raise ValueError("Missing or changed transition decision")
    if _summary(vote)["preferred"] != "second":
        raise ValueError("The listener chose the original balance")
    row, spec, details = _transition_input(evidence["transition_job"])
    sources, hashes = _transition_pair(row, details)
    if (
        details.get("transition_revision")
        or evidence["sha"] != hashes
        or evidence["sources"] != list(map(str, sources))
    ):
        raise ValueError("Transition pair differs from the recorded comparison")
    replay_pair(evidence)
    root = folder(row)
    preview = details["transition_preview"]
    origin = {
        "parent_job": row["id"],
        "parent_mix": details["retained"],
        "parent_sha256": details["playback"]["source_sha256"],
        "trial": trial,
        "choice": vote["choice"],
        "decided": vote["decided"],
        "decision_sha256": pin[0],
        "alternative_sha256": hashes[1],
        "original_sha256": hashes[0],
        "track": preview["track"],
        "automation": preview["edits"],
        "edit": "quieter first passage"
        if preview["edits"][0].get("kind") == "repeated_passage"
        else "level step smoothing",
    }
    receipt = details["delivery"]
    origin.update(parent_files(root, receipt, require_session="vocal" in spec["paths"]))
    return _enqueue_transition_revision(row, spec, sources[1], origin, dict(vote))


def stem_revision_comparison(job: str, whole_chain: bool = False) -> dict:
    """Blindly compare the saved baseline and the proposed stem mix, including held revisions. With whole_chain, compare the starting and retained mixes. No change to retention."""
    from jobs import review_result

    revision = review_result(job)
    origin = revision.get("stem_revision")
    if not origin:
        raise ValueError("Choose a completed stem revision")
    guard = revision["revision_check"]
    if whole_chain:
        folder = Path(revision["report"]).parent / "Revision"
        start = folder / (
            "Baseline.wav" if origin.get("chain_source") else "Parent.wav"
        )
        sha = origin.get("chain_sha256", origin["parent_sha256"])
        retained = revision["playback"]["source_sha256"]
        if sha == retained:
            raise ValueError(
                "The starting mix was retained. No different final audio to compare"
            )
        # A multi-edit preference cannot be attributed to an individual stem edit.
        return _compare(start, revision["retained"], mixer_hashes=[sha, retained])
    return _compare(
        Path(revision["report"]).parent / "Revision" / "Parent.wav",
        guard["local_mix"],
        mixer_hashes=[origin["parent_sha256"], guard["comparison"]["candidate_sha256"]],
        revision_jobs={"first": origin["parent_job"], "second": job},
    )


def vocal_revision_comparison(job: str) -> dict:
    """Blindly compare the parent mix and the local vocal revision, even after rollback. Technical holds remain in force."""
    from jobs import review_result

    revision = review_result(job)
    origin = revision.get("vocal_revision")
    if not origin:
        raise ValueError("Choose a completed listener-selected vocal revision")
    if guard := revision.get("revision_check"):
        baseline = Path(revision["report"]).parent / "Revision" / "Parent.wav"
        return _compare(
            baseline,
            guard["local_mix"],
            mixer_hashes=[
                origin["parent_sha256"],
                guard["comparison"]["candidate_sha256"],
            ],
            revision_jobs={"first": origin["parent_job"], "second": job},
        )
    parent = review_result(origin["parent_job"])

    def retained_hash(result):
        check = result["whole_mix"]
        return (
            check["source_sha256"]
            if check["technical_status"] != "pass"
            else check["candidate_sha256"]
        )

    return _compare(
        parent["retained"],
        revision["retained"],
        mixer_hashes=[retained_hash(parent), retained_hash(revision)],
        revision_jobs={"first": origin["parent_job"], "second": job},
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


def vocal_comparison(job: str) -> dict:
    """Start a blind preference trial for an adaptive vocal job. Only use the owner's answers for personalisation."""
    with database() as db:
        row = get(db, job)
    spec = production_spec(row)
    if (
        row["state"] != "complete"
        or not spec
        or not spec.get("whole_mix")
        or "vocal" not in spec["hashes"]
    ):
        raise ValueError("Choose a completed vocal production with a dry comparison")
    if verify_output(row) == "fail":
        raise ValueError("Resolve the technical failure before comparing")
    root = folder(row)
    report = json.loads((root / "Production.json").read_text())
    review = json.loads((root / "Review" / "Review.json").read_text())
    policy = spec["preferences"].get("vocal_policy", {})
    if policy.get("mode", "adaptive") != "adaptive":
        raise ValueError("Supply an adaptive vocal production")
    if not report["vocal"]["maximum_backing_reduction_db"] and not report["deess"].get(
        "applied_peak_cut_db", report["deess"]["peak_cut_db"]
    ):
        raise ValueError("No vocal treatment to compare")
    return _compare(
        root / "OriginalComparison" / "Dry.wav",
        root / "Review" / "Premaster.wav",
        {
            "processor": policy.get("processor", "broadband"),
            "expected": [report["whole_mix"]["source_sha256"], review["source_sha256"]],
            "style": spec["preferences"].get("style", "").strip().casefold(),
            "inputs": [spec["hashes"]["source"], spec["hashes"]["vocal"]],
        },
    )


def _pattern(rows, style, *, arrangement=False, processor="broadband", verify=False, mastering=False, alternative="driving"):
    seen = set()
    audio = set()
    options = ("sparse", alternative) if arrangement else ("dry", "adaptive")
    if mastering:
        options = ("premaster", "render")
    counts = dict.fromkeys((*options, "tie", "neither"), 0)
    trials = []
    invalid = repeated = legacy = 0
    for row in rows:
        try:
            evidence = json.loads(row["evidence"])
            context = evidence.get(
                "mastering_trial" if mastering else "arrangement_trial" if arrangement else "vocal_trial"
            )
            if not context or context["style"] != style:
                continue
            if arrangement:
                if tuple(context["pair"]) != options:
                    continue
            elif context.get("processor", "broadband") != processor:
                continue
            if mastering:
                if not context["eligible"]:
                    continue
                if verify and row["receipt"] is None:
                    raise ValueError("Missing mastering decision receipt")
            if context["expected"] != evidence["sha"]:
                raise ValueError("Comparison sources changed")
            inputs = context["inputs"]
            if (
                not isinstance(inputs, list)
                or not inputs
                or not all(isinstance(k, str) and k for k in inputs)
            ):
                raise ValueError("Invalid trial inputs")
            choice = row["choice"]
            if choice not in ("A", "B", "tie", "neither"):
                raise ValueError("Invalid trial decision")
            if verify:
                if not 0 < row["created"] <= row["decided"] <= time.time():
                    raise ValueError("Invalid trial time")
                if row["receipt"] is not None and row["receipt"] != _vote_hash(row):
                    raise ValueError("Recorded decision changed")
            if seen.intersection(inputs):
                repeated += 1
                continue
            if verify:
                decoded = replay_pair(evidence)
                with database() as db:
                    current = db.execute(
                        _PERSONAL_ROWS + " WHERE l.id=?", (row["id"],)
                    ).fetchone()
                if not current or dict(current) != dict(row):
                    raise ValueError("Trial changed during replay")
                if audio.intersection(decoded):
                    repeated += 1
                    continue
                audio.update(decoded)
                legacy += int(row["receipt"] is None)
            if choice in ("A", "B"):
                choice = options[evidence["order"][int(choice == "B")]]
            seen.update(inputs)
            counts[choice] += 1
            trials.append(row["id"])
            if len(trials) == 12:
                break
        except (*VERIFY_ERRORS, AttributeError):
            invalid += 1
    winner = next(
        (k for k in options if counts[k] >= 3 and counts[k] * 4 >= 3 * len(trials)),
        None,
    )
    return {
        "style": style,
        "counts": counts,
        "trial_ids": trials,
        "recommendation": winner,
        "unverified": invalid,
        "repeated": repeated,
        "legacy_unpinned": legacy,
    }


_PERSONAL_ROWS = """SELECT l.*,p.sha AS receipt FROM listening l
    LEFT JOIN preference_receipts p ON p.trial=l.id"""


def _personal(style, *, arrangement=False, processor="selective", mastering=False, alternative="driving"):
    if style is None:
        style = studio_preferences().get("style", "")
    marker = '"arrangement_trial"' if arrangement else '"vocal_trial"'
    if mastering:
        marker = '"mastering_trial"'
    with database() as db:
        rows = db.execute(
            _PERSONAL_ROWS
            + """
           WHERE l.choice IS NOT NULL AND instr(l.evidence,?)>0
           ORDER BY l.decided DESC,l.rowid DESC""",
            (marker,),
        ).fetchall()
    # Release SQLite's writer lock before running any external decoders.
    return _pattern(
        rows,
        style.strip().casefold(),
        arrangement=arrangement,
        alternative=alternative,
        mastering=mastering,
        processor=processor,
        verify=True,
    )


def vocal_preferences(style: str | None = None, processor: str = "selective") -> dict:
    """Reproduce and count up to 12 distinct personal vocal comparisons. Skip changed or unavailable trials and repeated decoded audio."""
    if processor not in ("selective", "broadband"):
        raise ValueError("Choose selective or broadband")
    return {**_personal(style, processor=processor), "processor": processor}


def mastering_preferences(processor: str, style: str | None = None) -> dict:
    """Replay up to 12 distinct personal blind trials for linked peaks or loudnorm.
    Recommendations never establish release approval or independent listener acceptance.
    """
    if processor not in ("linked peaks", "loudnorm"):
        raise ValueError("Choose linked peaks or loudnorm")
    return {**_personal(style, processor=processor, mastering=True), "processor": processor}


def freeze_mastering(prefs):
    """Pin both eligible processors before queueing, outside any worker transaction."""
    style = prefs.get("style", "")
    policy = {name: mastering_preferences(name, style)
              for name in ("linked peaks", "loudnorm")}
    return {**prefs, "mastering_policy": policy}


def arrangement_preferences(style: str | None = None, alternative: str = "driving") -> dict:
    """Replay up to 12 personal sparse versus driving or sparse versus swing comparisons.
    Verify guide audio and saved MIDI before counting. Each pairing is counted separately.
    """
    if alternative not in ("driving", "swing"):
        raise ValueError("Choose driving or swing as the alternative to sparse")
    return _personal(style, arrangement=True, alternative=alternative)


def freeze_policy(prefs, override):
    requested = override or prefs.get("vocal_chain", "adaptive")
    if requested not in ("adaptive", "dry", "learn"):
        raise ValueError("Choose dry, adaptive or learn for vocal_chain")
    policy = {
        "requested": requested,
        "deess_mode": "level_aware",
        "render_check": 1,
        "processor": "selective",
        "origin": "instruction"
        if override
        else "saved"
        if "vocal_chain" in prefs
        else "default",
    }
    if requested == "learn":
        pattern = vocal_preferences(prefs.get("style", ""))
        policy.update(pattern)
        policy["mode"] = pattern["recommendation"] or "adaptive"
    else:
        policy["mode"] = requested
    return {**prefs, "vocal_policy": policy}


def playback_feedback(
    job: str, device: str, note: str, second: float | None = None
) -> dict:
    """Log a listener's explicit observation of the retained full WAV played on real hardware.
    Never infer feedback from a simulation, prediction or technical test. Does not count as a blind vote.
    """
    from jobs import review_result

    if device not in (
        "monitors",
        "headphones",
        "earbuds",
        "mobile",
        "car",
        "small speakers",
        "other",
    ):
        raise ValueError("Name a supported physical playback device")
    if not 1 <= len(note.strip()) <= 500:
        raise ValueError("Provide a listener observation of 1 to 500 characters")
    result = review_result(job)
    if "playback" not in result:
        raise ValueError("Choose a verified production with playback checks")
    path = media(result["retained"])
    info = inspect_audio(path)
    if second is not None and not 0 <= second < info["frames"] / info["rate"]:
        raise ValueError("Timestamp outside retained recording")
    sha = result["playback"]["source_sha256"]
    if digest(path) != sha:
        raise ValueError("Retained version changed")
    data = {
        "evidence": "listener_reported",
        "sha256": sha,
        "second": second,
        "observation": note.strip(),
    }
    with database() as db:
        if get(db, job)["state"] != "complete":
            raise ValueError("Production state changed")
        db.execute(
            "INSERT INTO history VALUES(?,?,?,?,?)",
            (
                job,
                time.time(),
                "playback_feedback",
                device,
                json.dumps(data, allow_nan=False),
            ),
        )
    return {
        "job": job,
        "device": device,
        "evidence": data["evidence"],
        "blind_vote": False,
        "release_approved": False,
    }
