"""Carry path-free room evidence and byte-exact input copies through production."""

import shutil
from pathlib import Path

from bounce import digest
from projects import media


def pin(report, receipt, sha):
    if digest(receipt) != sha:
        raise ValueError("Room receipt changed")
    guard = report["guard"] or {}
    effect = report["effect"]
    policy = report["policy"]
    decision = {
        "created": report["created"],
        "selected": report["selected"],
        "reason": report["reason"],
        "return_track": report["return_track"],
        "hashes": report["hashes"],
        "receipt_sha256": sha,
        "return_sha256": effect["sha256"],
        "session_sha256": report["dry" if report["selected"] == "dry" else "candidate"][
            "session_sha256"
        ],
        "settings": {
            k: effect[k]
            for k in (
                "synthetic_decay_s",
                "predelay_frames",
                "sample_rate",
                "return_db",
                "tail_frames",
                "safety_trim_db",
            )
        },
        "recommendation": policy["recommendation"],
        "counts": policy.get("counts", {}),
        "trial_ids": policy.get("trial_ids", []),
        "status": guard.get("status", "not tried"),
        "reasons": guard.get("reasons", []),
    }
    if guard.get("previews"):
        decision["previews"] = guard["previews"]
        decision["original_levels"] = guard["original_levels"]
    return {"directory": str(receipt.parent), "decision": decision}


def assets(decision):
    hashes = decision["hashes"]
    if "source" not in hashes or set(hashes) - {"source", "backing", "impulse"}:
        raise ValueError("Unexpected room input roles")
    files = {"Room/" + k + ".wav": v for k, v in hashes.items()}
    if "previews" in decision:
        levels = decision["previews"]
        if not abs(levels["A"]["lufs"] - levels["B"]["lufs"]) <= 0.2:
            raise ValueError("Unmatched room previews")
        for label in "AB":
            files["Room/" + label + ".wav"] = levels[label]["sha256"]
    return files


def copy_room(folder, origin, bundle):
    root = media(origin["directory"])
    decision = origin["decision"]
    if not bundle or bundle["session_sha256"] != decision["session_sha256"]:
        raise ValueError("Room session differs from submitted decision")
    receipt = root / "RoomSession.json"
    if receipt.resolve() != receipt or digest(receipt) != decision["receipt_sha256"]:
        raise ValueError("Room preparation report changed")
    copy_assets(folder, root, decision)
    return decision


def copy_assets(folder, root, decision):
    """Copy fixed room filenames only, rechecking the source and destination."""
    (folder / "Room").mkdir(mode=0o700)
    copies = {}
    for name, sha in assets(decision).items():
        path = root / Path(name).name
        if path.resolve() != path or not path.is_file() or path.stat().st_nlink != 1:
            raise ValueError("Invalid room source")
        with path.open("rb") as src, (folder / name).open("xb") as dst:
            shutil.copyfileobj(src, dst)
        if digest(folder / name) != sha or digest(path) != sha:
            raise ValueError("Room asset changed")
        copies[Path(name).stem] = str(folder / name)
    return copies


def verify_selection(decision, editable, bundle):
    tracks = editable["tracks"]
    selected = decision["selected"]
    if (
        selected not in ("dry", "room")
        or len(tracks) != decision["return_track"]
        or len(tracks) != 2 + int("backing" in decision["hashes"])
        or bundle["session_sha256"] != decision["session_sha256"]
        or tracks[-1]["sha256"] != decision["return_sha256"]
        or tracks[-1]["controls"]["mute"] is not (selected == "dry")
        or (
            selected == "room"
            and (
                decision["recommendation"] != "room"
                or decision["status"] != "pass"
                or not decision.get("previews")
            )
        )
    ):
        raise ValueError("Room decision does not match the delivered return")
