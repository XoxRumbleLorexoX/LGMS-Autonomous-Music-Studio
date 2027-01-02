"""Portable, local audio inventory. Only inspect known outputs inside a delivery."""

import hashlib
import json
import shutil
import wave
from pathlib import Path

import change_history
from bounce import digest
from input_copies import ROLES
from playback import PROFILES
from projects import media
from revision_guard import checkpoint_origin, verify_chain_decision


def _file(root, name):
    path = root / name
    if path.resolve() != path or not path.is_file() or path.stat().st_nlink != 1:
        raise ValueError("Missing or linked delivery file: " + name)
    return path


def _json(root, name):
    path = _file(root, name)
    if path.stat().st_size > 2_000_000:
        raise ValueError("Oversized delivery record")
    return json.loads(path.read_text())


def _pair(items, prefix, levels):
    for label in "AB":
        items[prefix + label + ".wav"] = levels[label]["sha256"]


def _review_files(review):
    items = {
        "Premaster.wav": review["source_sha256"],
        "Candidate.wav": review["candidate_sha256"],
    }
    _pair(items, "", review["previews"])
    if review.get("earlier_previews"):
        items["Earlier.wav"] = review["trials"][0]["sha256"]
        _pair(items, "Earlier", review["earlier_previews"])
    return items


def copy_review(folder, result):
    """Keep external GarageBand audition files available after the pass folder moves."""
    src = media(result["folder"])
    dest = folder / "Review"
    review = _json(src, "Review.json")
    expected = _review_files(review)
    expected["Review.json"] = digest(src / "Review.json")
    if shutil.disk_usage(folder).free < sum(
        _file(src, n).stat().st_size for n in expected
    ):
        raise ValueError("Insufficient space for a local review copy")
    dest.mkdir(mode=0o700)
    for name, sha in expected.items():
        with _file(src, name).open("rb") as inp, (dest / name).open("xb") as out:
            shutil.copyfileobj(inp, out)
        if digest(dest / name) != sha:
            raise ValueError("Review changed while copying")
    return {**result, "folder": str(dest)}


def _expected(report, review):
    items = {
        "Report.html": report["report_sha256"],
        "Review/Review.json": report["review_sha256"],
    }
    for name, sha in _review_files(review).items():
        items["Review/" + name] = sha
    if history := report.get("change_history"):
        items[change_history.NAME] = history["sha256"]
        if prior_hash := change_history.origin(report).get("parent_history_sha256"):
            items[change_history.PRIOR] = prior_hash
    inputs = report["input_backups"]
    if "source" not in inputs or set(inputs) - set(ROLES):
        raise ValueError("Invalid delivery input roles")
    for key, sha in inputs.items():
        items["Inputs/" + key + ".wav"] = sha
    from stem_session import bundle_files

    if dry := report.get("dry_bundle"):
        if "vocal" not in inputs or dry["tracks"] != {
            "Stem-01.wav": inputs["source"],
            "Stem-02.wav": inputs["vocal"],
        }:
            raise ValueError("Dry stem inputs changed")
        items.update(
            {
                "OriginalComparison/" + name: sha
                for name, sha in bundle_files(dry, dry["mix_sha256"]).items()
            }
        )
    if bundle := report.get("stem_bundle"):
        if set(inputs) - {"source", "reference"} or "stem_session_sha256" in report:
            raise ValueError("Conflicting session types")
        items.update(bundle_files(bundle, inputs["source"]))
    names = {"Mono.wav", "Quiet.wav", "SmallSpeaker.wav"}
    if "vocal" in inputs:
        names.update(["Lead.wav", "Backing.wav", "VocalMix.wav"])
    if "stem_session_sha256" in report:
        if "vocal" not in inputs:
            raise ValueError("Unexpected stem session")
        items["MixSession.json"] = report["stem_session_sha256"]
    for name in names:
        items[name] = report["checks"][name]
    for name in PROFILES:
        items["Playback/" + name + ".wav"] = report["playback"]["profiles"][name][
            "sha256"
        ]
    if whole := report.get("whole_mix"):
        original = "Baseline" if "baseline" in inputs else "Dry"
        items["OriginalComparison/" + original + ".wav"] = whole["source_sha256"]
        _pair(items, "OriginalComparison/", whole["previews"])
    if guard := report.get("revision_check"):
        items["Revision/Parent.wav"] = guard["comparison"]["source_sha256"]
        origin = checkpoint_origin(report.get("preferences", {})) or {}
        if sha := origin.get("parent_premaster_sha256"):
            items["Revision/ParentPremaster.wav"] = sha
        if prior := origin.get("parent_bundle"):
            if (
                not (report.get("stem_bundle") or "vocal" in inputs)
                or prior["session_sha256"] != origin["parent_session_sha256"]
                or origin["parent_sha256"] != items["Revision/Parent.wav"]
            ):
                raise ValueError("Previous editable session identity changed")
            items.update(
                {
                    "Revision/" + name: sha
                    for name, sha in bundle_files(prior, prior["mix_sha256"]).items()
                }
            )
        verify_chain_decision(origin, guard, report["playback"]["source_sha256"])
        if chain := guard.get("chain_comparison"):
            items["Revision/Baseline.wav"] = chain["source_sha256"]
            _pair(items, "Revision/Chain", chain["previews"])
        _pair(items, "Revision/", guard["comparison"]["previews"])
    ref = report.get("reference_comparison", {})
    if ref.get("status") == "matched":
        _pair(items, "ReferenceComparison/", ref["previews"])
    if "harmony_requested" in report or "harmony_preview" in report:
        from vocal_harmony import delivery_files

        items.update(delivery_files(report))
    for kind in ("Pitch", "Timing", "Transition"):
        item = report.get(kind.lower() + "_preview")
        if item and item["status"] == "preview":
            prefix = kind + "/"
            items[prefix + "Alternative.wav"] = item["alternative_sha256"]
            _pair(items, prefix, item["previews"])
            if item.get("context", {}).get("status") == "preview":
                _pair(items, prefix + "Context/", item["context"]["previews"])
    for kind in ("Hum", "Polarity"):
        for role, item in report.get(kind.lower() + "_previews", {}).items():
            if role not in ("source", "vocal"):
                raise ValueError("Unexpected delivery stem")
            if item["status"] != "preview":
                continue
            prefix = kind + "-" + role + "/"
            items[prefix + "Alternative.wav"] = item["alternative_sha256"]
            _pair(items, prefix, item["previews"])
            if kind == "Polarity":
                for label in ("MonoA", "MonoB"):
                    items[prefix + label + ".wav"] = item["mono"][label]
    return items


def inventory(root, report):
    review = _json(root, "Review/Review.json")
    if "mastering_policy" in report.get("preferences", {}):
        from review import verify_mastering_policy

        verify_mastering_policy(review, report["preferences"]["mastering_policy"])
    items = _expected(report, review)
    if room := report.get("room"):
        from room_delivery import assets, verify_selection

        items.update(assets(room))
        verify_selection(
            room, _json(root, "Editable/MixSession.json"), report["stem_bundle"]
        )
    if "listening_cues" in report:
        import cue_pairs

        clips, clip_files = cue_pairs.build(root, report, review)
        if not clips or clips != report["listening_cues"]:
            raise ValueError("Listening cue selection changed")
        items.update(clip_files)
    retained = (
        Path(report["retained"])
        .relative_to(Path(report["review"]["folder"]).parent)
        .as_posix()
    )
    selected = review["selected_file"]
    if (
        selected not in ("Candidate.wav", "Premaster.wav")
        or retained
        not in {
            "Review/" + selected,
            "OriginalComparison/Dry.wav",
            "OriginalComparison/Baseline.wav",
            "Revision/Parent.wav",
        }
        or items.get(retained) != report["playback"]["source_sha256"]
        or report["release_approved"] is not False
    ):
        raise ValueError("Invalid retained delivery choice")
    stems = ["Backing.wav", "Lead.wav"] if "vocal" in report["input_backups"] else []
    if report.get("stem_files", []) != stems or report["technical_status"] not in (
        "pass",
        "review",
        "fail",
    ):
        raise ValueError("Invalid delivery metadata")
    files = {}
    for name, sha in sorted(items.items()):
        path = _file(root, name)
        if digest(path) != sha:
            raise ValueError("Delivery checksum mismatch: " + name)
        info = {"sha256": sha, "bytes": path.stat().st_size}
        if name.endswith(".wav"):
            with wave.open(str(path), "rb") as audio:
                info.update(
                    rate=audio.getframerate(),
                    channels=audio.getnchannels(),
                    frames=audio.getnframes(),
                    bits=8 * audio.getsampwidth(),
                )
                if not audio.getnframes():
                    raise ValueError("Empty delivery audio")
                audio.setpos(audio.getnframes() - 1)
                if (
                    len(audio.readframes(1))
                    != audio.getnchannels() * audio.getsampwidth()
                ):
                    raise ValueError("Truncated delivery audio")
        files[name] = info
    session = {}
    premaster = "Review/Premaster.wav"
    if bundle := report.get("stem_bundle"):
        from stem_session import verify_bundle

        replay = verify_bundle(root, bundle)
        stems = ["Editable/" + name for name in sorted(bundle["tracks"])]
        session = {
            "stem_session": "Editable/MixSession.json",
            "stem_session_sha256": bundle["session_sha256"],
            "stem_replay_error": replay["maximum_sample_error"],
        }
    if room:
        session["room"] = room
    if "MixSession.json" in files:
        from stem_session import verify_production_session

        verify_production_session(_json(root, "MixSession.json"), files)
        session = {
            "stem_session": "MixSession.json",
            "stem_session_sha256": files["MixSession.json"]["sha256"],
        }
    if dry := report.get("dry_bundle"):
        from stem_session import verify_dry_bundle

        if retained != "OriginalComparison/Dry.wav":
            raise ValueError("Unexpected dry stem selection")
        error = verify_dry_bundle(root / "OriginalComparison", dry)
        path = "OriginalComparison/Editable/MixSession.json"
        session.update(
            processed_stem_session="MixSession.json",
            dry_stem_session=path,
            stem_session=path,
            stem_session_sha256=dry["session_sha256"],
            dry_maximum_sample_error=error,
            trial_premaster=premaster,
        )
        premaster = retained
        stems = [
            "OriginalComparison/Editable/" + name for name in sorted(dry["tracks"])
        ]
    origin = checkpoint_origin(report.get("preferences", {})) or {}
    transition = report.get("preferences", {}).get("transition_revision")
    if transition:
        decision = report["revision_check"]
        if (
            origin["alternative_sha256"] != report["input_backups"]["source"]
            or origin["parent_sha256"] != files["Revision/Parent.wav"]["sha256"]
            or decision["keep_parent"] != (retained == "Revision/Parent.wav")
            or bool(origin.get("parent_bundle")) != ("vocal" in report["input_backups"])
        ):
            raise ValueError("Transition revision identity changed")
        if not origin.get("parent_bundle"):
            session.update(
                previous_premaster="Revision/ParentPremaster.wav",
                trial_premaster=premaster,
            )
            if decision["keep_parent"]:
                premaster = session["previous_premaster"]
    if prior := origin.get("parent_bundle"):
        from stem_session import verify_bundle, verify_revision_controls

        previous = verify_bundle(root / "Revision", prior)
        if report.get("stem_bundle"):
            verify_revision_controls(
                _json(root, "Revision/Editable/MixSession.json"),
                _json(root, "Editable/MixSession.json"),
                origin,
            )
        elif (
            not transition
            and origin["alternative_sha256"] != report["input_backups"]["vocal"]
        ):
            raise ValueError("Vocal revision input changed")
        held = report["revision_check"]["keep_parent"]
        if held != (retained == "Revision/Parent.wav"):
            raise ValueError("Retained stem decision changed")
        session.update(
            trial_stem_session=session["stem_session"],
            trial_stem_session_sha256=session["stem_session_sha256"],
            previous_stem_session="Revision/Editable/MixSession.json",
            previous_stem_session_sha256=prior["session_sha256"],
        )
        if origin.get("parent_premaster_sha256"):
            session.update(
                previous_premaster="Revision/ParentPremaster.wav",
                trial_premaster=premaster,
            )
            if held:
                premaster = session["previous_premaster"]
        if held:
            stems = ["Revision/Editable/" + name for name in sorted(prior["tracks"])]
            session.update(
                stem_session=session["previous_stem_session"],
                stem_session_sha256=prior["session_sha256"],
                stem_replay_error=previous["maximum_sample_error"],
            )
    if "listening_cues" in report:
        session["listening_cues"] = clips
    if "change_history" in report:
        change_history.verify(root, report, review)
        session["change_history"] = report["change_history"]
    if "project_identity" in report:
        from project_delivery import verify_projects

        session["garageband"] = verify_projects(root, report, retained)
    candidate = (
        retained == "Review/Candidate.wav" and report["technical_status"] == "pass"
    )
    return {
        "version": 1,
        **session,
        "retained": retained,
        "premaster": premaster,
        "candidate": "Review/Candidate.wav" if candidate else None,
        "technical_status": report["technical_status"],
        "release_approved": False,
        "stems": stems,
        "alternatives": [
            n
            for n in files
            if n.endswith("/Alternative.wav") or n == "Harmony/Layered.wav"
        ],
        "backups": [n for n in files if n.startswith("Inputs/")],
        "editable_project_included": "garageband" in session,
        "files": files,
    }


def receipt(root, report):
    manifest = _file(root, "Production.json")
    raw = manifest.read_bytes()
    if json.loads(raw) != json.loads(json.dumps(report, allow_nan=False)):
        raise ValueError("Production manifest changed before receipt")
    result = report["delivery"]
    packages = list(result.get("garageband", {}).get("packages", {}).values())
    return {
        "manifest": str(manifest),
        "manifest_sha256": hashlib.sha256(raw).hexdigest(),
        "premaster_sha256": result["files"][result["premaster"]]["sha256"],
        "verified_files": len(result["files"]) + sum(p["files"] for p in packages),
        "verified_bytes": sum(i["bytes"] for i in result["files"].values())
        + sum(p["bytes"] for p in packages),
        **{k: v for k, v in result.items() if k != "files"},
    }


def verify_delivery(folder: str = "", expected_sha256: str = "", job: str = "",
                    export_request_id: str = "") -> dict:
    """Check a production folder locally. Supply export_request_id for a direct GarageBand production or job for a completed worker’s saved hash, even when the originals are offline. Omit folder for the job's original location. A separately supplied Production.json hash must also match. Replays supported vocal mixes from archived WAVs. No original source verification, edits or release approval."""
    pinned = None
    if export_request_id:
        from export_requests import production_pin

        if job:
            raise ValueError("Choose a job or a direct export request")
        manifest, pinned = production_pin(export_request_id)
        if not folder:
            folder = str(manifest.parent)
    if job:
        from jobs import (
            _recorded_hash,
            database,
            get,
            production_spec,
        )
        from jobs import folder as job_folder

        with database() as db:
            row = get(db, job)
            if row["state"] != "complete" or not row["sha"].startswith("pass:"):
                raise ValueError("Choose a completed production job")
            pinned = _recorded_hash(db, row, require=True)
        if not pinned:
            raise ValueError(
                "No saved worker hash. Verify by folder and an independent manifest hash instead"
            )
        if expected_sha256 and expected_sha256 != pinned:
            raise ValueError("Supplied hash conflicts with the worker record")
        if not folder:
            folder = str(job_folder(row))
        spec = production_spec(row)
    if not folder:
        raise ValueError("Supply a delivery folder or completed job")
    root = media(folder)
    path = _file(root, "Production.json")
    sha = digest(path)
    if (expected_sha256 and sha != expected_sha256) or (pinned and sha != pinned):
        raise ValueError("Production manifest changed")
    report = _json(root, "Production.json")
    if "delivery" not in report:
        raise ValueError("This production predates the delivery inventory")
    if job and report.get("input_backups") != spec["hashes"]:
        raise ValueError("Delivery inputs differ from the queue")
    if inventory(root, report) != report["delivery"]:
        raise ValueError("Delivery inventory changed")
    replay = None
    if (
        "render_check" in report.get("preferences", {}).get("vocal_policy", {})
        or "vocal_replay" in report
    ):
        from production import _matches_controls, replay_vocal

        replay = replay_vocal(root, report)
        if not _matches_controls(report.get("vocal_replay"), replay):
            raise ValueError("Vocal replay record changed")
    transitions = report.get("diagnosis", {}).get("transition_map", {})
    checked_repeat = False
    if transitions.get("repeated_passages") or any(
        e.get("kind") == "repeated_passage"
        for e in report.get("transition_preview", {}).get("edits", [])
    ):
        from structure import verify_map
        from transition_preview import verify_transition

        hashes = report["input_backups"]
        verify_map(
            root / "Inputs" / "source.wav",
            "backing" if "vocal" in hashes else "mix",
            transitions,
            sample_offsets="repeat_alignment" in transitions,
        )
        if report.get("transition_requested") or "transition_preview" in report:
            verify_transition(
                root, hashes["source"], transitions, report.get("transition_preview")
            )
            checked_repeat = any(
                e.get("kind") == "repeated_passage"
                for e in report["transition_preview"]["edits"]
            )
    result = receipt(root, report)
    if checked_repeat:
        result["repeat_edit_replayed"] = True
    if replay:
        result["vocal_replay"] = replay
    if result["manifest_sha256"] != sha:
        raise ValueError("Production manifest changed during verification")
    return {
        **result,
        "external_hash_checked": bool(expected_sha256 or pinned),
        "worker_hash_checked": bool(job and pinned),
        "export_hash_checked": bool(export_request_id and pinned),
        "original_sources_checked": False,
        "verified_input_hashes": report["input_backups"],
    }
