"""Prepare a dry or learned room mix, keeping an editable return and verified inputs."""

import json
import shutil
import tempfile
import time
import wave
from pathlib import Path

from bounce import digest
from engineering import loudness
from projects import media
from review import matched_previews
from revision_guard import _compare, _decision
from room import convolution_reverb, validate_room
from room_learning import _identity, _policy
from stem_session import mix_stems, verify_stem_session


def _pad(src, path, tail):
    with (
        wave.open(str(src)) as reader,
        path.open("xb") as stream,
        wave.open(stream, "wb") as writer,
    ):
        writer.setparams(reader.getparams())
        while block := reader.readframes(65536):
            writer.writeframesraw(block)
        writer.writeframesraw(
            bytes(reader.getnchannels() * reader.getsampwidth() * tail)
        )


def _guard(root, dry, room):
    paths = [Path(item["mix"]) for item in (dry, room)]
    meters = [loudness(str(p)) for p in paths]
    levels = matched_previews(root, *paths, meters, lambda stage: None)
    check = _compare(root / "A.wav", root / "B.wav", True)
    # The dry stem is deliberately padded with silence to fit the room decay.
    if (
        check["candidate"]["tail_seconds"] < check["source"]["tail_seconds"]
        and "tail_seconds changed" in check["review"]
    ):
        check["review"].remove("tail_seconds changed")
        check["expected_decay_extension"] = True
    if meters[1]["dbtp"] > -1:
        check["failures"].append("Unmatched room mix exceeds -1 dBTP")
    decision = _decision(check, "pass")
    check["technical_status"] = decision["status"]
    return {
        **decision,
        "comparison": check,
        "previews": levels,
        "original_levels": meters,
    }


def prepare_room_session(
    source: str,
    backing: str | None = None,
    impulse: str | None = None,
    decay_s: float = 1.2,
    predelay_ms: float = 18,
    return_db: float = -16,
    style: str | None = None,
    queue_production: bool = False,
    request_id: str = "",
) -> dict:
    """Create an editable local room session from aligned PCM WAVs. Keep the return muted
    unless other verified personal trials favour it and technical checks pass.
    Set queue_production only to authorise production of the selected session. Reuse request_id to retrieve a prior queued result."""
    arguments = locals().copy()
    from submissions import submission

    if request_id and not queue_production:
        raise ValueError("Use request_id only for queued room sessions")
    with submission("prepare_room_session", arguments) as (request, prior):
        if prior is not None:
            return prior
        arguments.pop("request_id")
        return _prepare(**arguments, request=request)


def _prepare(
    source,
    backing,
    impulse,
    decay_s,
    predelay_ms,
    return_db,
    style,
    queue_production,
    request,
):
    from jobs import VERIFY_ERRORS, _queue_production
    from room_delivery import pin

    validate_room(impulse, decay_s, predelay_ms, return_db)
    paths = {"source": media(source)}
    if backing is not None:
        paths["backing"] = media(backing)
    if impulse is not None:
        paths["impulse"] = media(impulse)
    shape = None
    for role, path in paths.items():
        if path.suffix.lower() != ".wav":
            raise ValueError("Use integer PCM WAV files")
        with wave.open(str(path)) as reader:
            rate, n = reader.getframerate(), reader.getnframes()
            if reader.getnchannels() not in (1, 2) or not 16000 <= rate <= 192000:
                raise ValueError("Use mono/stereo WAV at 16–192 kHz")
            if role == "impulse":
                if rate != shape[0] or not 0 < n <= 8 * rate:
                    raise ValueError("Use a same-rate impulse up to 8 seconds")
            elif n < rate or (shape and shape != (rate, n)):
                raise ValueError("Align take and backing, at least one second")
            else:
                shape = (rate, n)
    if shape[1] * 2 > 32_000_000 and impulse is None:
        raise ValueError("Stereo room exceeds the session size limit")
    hashes = {k: digest(p) for k, p in paths.items()}
    if len(set(hashes.values())) != len(paths):
        raise ValueError("Choose distinct inputs")
    root = Path(tempfile.mkdtemp(prefix="LGMS-RoomSession-", dir=media(".")))
    copies = {}
    for key, path in paths.items():
        target = root / (key + ".wav")
        with path.open("rb") as src, target.open("xb") as dst:
            shutil.copyfileobj(src, dst)
        if digest(target) != hashes[key]:
            raise ValueError("Backup mismatch")
        copies[key] = str(target)
    tracks = [copies[k] for k in ("source", "backing") if k in copies]
    policy = _policy(
        style,
        backing is not None,
        copies.get("impulse"),
        decay_s,
        predelay_ms,
        return_db,
        exclude={_identity(p) for p in tracks},
    )
    fx = convolution_reverb(
        copies["source"],
        str(root / "Return.wav"),
        copies.get("impulse"),
        decay_s,
        predelay_ms,
        return_db,
        True,
    )
    padded = []
    edits = []
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        for i, path in enumerate(tracks, 1):
            target = Path(tmp) / f"{i}.wav"
            _pad(path, target, fx["tail_frames"])
            padded.append(str(target))
            edits.append({"track": i, "gain_db": fx["safety_trim_db"]})
        index = len(tracks) + 1
        dry = mix_stems([*padded, fx["output"]], edits=[{"track": index, "mute": True}])
    selected = dry
    candidate = None
    guard = None
    reason = (
        "Dry preference"
        if policy["recommendation"] == "dry"
        else "Insufficient verified room preference"
    )
    if policy["recommendation"] == "room":
        candidate = mix_stems(
            session=dry["session"],
            expected_sha256=dry["session_sha256"],
            edits=[*edits, {"track": index, "mute": False}],
        )
        try:
            guard = _guard(root, dry, candidate)
        except VERIFY_ERRORS as error:
            guard = {
                "status": "unverified",
                "keep_parent": True,
                "reasons": ["Room comparison unavailable", type(error).__name__],
            }
        reason = "Room did not clear technical checks"
        if not guard["keep_parent"]:
            selected = candidate
            reason = "Room preference and technical checks passed"
    for item in (dry, candidate):
        if item:
            verify_stem_session(item["session"], item["session_sha256"])
    if digest(Path(fx["output"])) != fx["sha256"] or any(
        digest(paths[k]) != h or digest(Path(copies[k])) != h for k, h in hashes.items()
    ):
        raise ValueError("Room input or return changed")
    report = {
        "created": time.time(),
        "backups": copies,
        "hashes": hashes,
        "policy": policy,
        "effect": fx,
        "return_track": index,
        "dry": dry,
        "candidate": candidate,
        "guard": guard,
        "selected": "dry" if selected is dry else "room",
        "reason": reason,
        "release_approved": False,
    }
    receipt = root / "RoomSession.json"
    with receipt.open("x") as out:
        json.dump(report, out, indent=2, allow_nan=False)
    result = {
        **selected,
        "selected": report["selected"],
        "reason": reason,
        "return_track": index,
        "policy": policy,
        "report": str(receipt),
        "report_sha256": digest(receipt),
    }
    if queue_production:
        result["production"] = _queue_production(
            selected["session"],
            "",
            "",
            None,
            "",
            "",
            None,
            selected["session_sha256"],
            request=request,
            preparation=result,
            room_origin=pin(report, receipt, result["report_sha256"]),
        )
    return result
