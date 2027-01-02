"""A bounded production pass for aligned, user-supplied PCM assets."""

import itertools
import json
import shutil
import tempfile
import wave
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
from scipy import signal
from scipy.io import wavfile

from bounce import digest, inspect_audio, standard_pcm
from critic import compare_sections
from delivery import write_report
from delivery_inventory import copy_review, inventory, receipt
from diagnosis import diagnose
from dynamics import deess
from engineering import db, pcm
from harmonic_map import analyse as analyse_harmony
from input_copies import ROLES, snapshot_inputs, verify_inputs
from jobs import studio_preferences
from listening import freeze_policy
from outcome import HOLD, mix_review, stem_review
from pitch_preview import render_pitch, verify_pitch
from playback import render_checks
from projects import media
from reference_pair import render_reference
from release import release_check
from review import _audition, matched_previews
from structure import analyse as analyse_transitions
from timing_preview import render_timing, verify_timing
from vendor.svedki.analysis.gbanalyze import rhythm, tonality
from vocal_context import KINDS, render_context, verify_context
from vocal_review import analyse_lead
from vocal_space import make_space


def _geometry(path):
    if path.suffix.lower() != ".wav" or not path.is_file():
        raise ValueError("Supply a standalone integer WAV")
    with wave.open(str(path)) as f:
        rate = f.getframerate()
        if (
            rate < 16000
            or f.getnframes() < rate
            or f.getnframes() * f.getnchannels() > 32_000_000
        ):
            raise ValueError(
                "Use at least 1 s, 16 kHz or higher and up to 32 million channel samples"
            )
    return rate, f.getnframes()


def _load(path):
    _geometry(path)
    return pcm(path)


def _rms(x):
    return float(np.sqrt(np.mean(np.square(x, dtype=np.float64))))


def _levels(x, rate):
    mono = x.mean(axis=1)
    strongest = x[:, np.argmax(np.mean(x * x, axis=0))]
    bands = {
        "bass": (30, 200),
        "low_mid": (200, 700),
        "presence": (1000, 4500),
        "upper": (4500, 7800),
    }
    energy = {k: 0.0 for k in bands}
    total = 0.0
    sections = []
    for start in range(0, len(x), rate * 8):
        window = strongest[start : start + rate * 8]
        block = x[start : start + rate * 8]
        if len(window) < rate // 4:
            continue
        f, p = signal.welch(window, rate, nperseg=min(4096, len(window)))
        total += float(p.sum())
        for key, (lo, hi) in bands.items():
            energy[key] += float(p[(f >= lo) & (f < hi)].sum())
        sections.append(
            {
                "start_s": start / rate,
                "rms_dbfs": round(db(_rms(block)), 2),
                "mono_change_db": round(
                    db(_rms(mono[start : start + len(block)])) - db(_rms(block)), 2
                ),
            }
        )
    return {
        "band_fraction": {k: v / max(total, 1e-20) for k, v in energy.items()},
        "sections": sections,
    }


def _presence(x, rate):
    # Compare only active vocal windows in the same speech-presence band.
    sos = signal.butter(3, [1000, 4500], fs=rate, btype="bandpass", output="sos")
    filtered = signal.sosfilt(sos, x, axis=0)
    return np.array(
        [db(_rms(filtered[i : i + rate // 4])) for i in range(0, len(x), rate // 4)]
    )


def _broadband_mix(backing, voice, rate, adaptive):
    v, b = _presence(voice, rate), _presence(backing, rate)
    active = (v > max(-60, float(np.percentile(v, 95)) - 24)) & (b > -60)
    if adaptive and not active.any():
        raise ValueError("No simultaneous vocal and backing presence detected")
    gap = b[active] - v[active]
    # Reduce the backing only when vocal energy competes, up to 2.5 dB.
    reduction = np.where(active, np.clip((b - v + 2) * 0.4, 0, 2.5), 0)
    if not adaptive:
        reduction.fill(0)
    smoothed = signal.convolve(reduction, [0.2, 0.6, 0.2], mode="same")
    anchors = (np.arange(len(v)) + 0.5) * (rate // 4)
    out = np.empty(
        (len(backing), max(backing.shape[1], voice.shape[1])), dtype=np.float32
    )
    for start in range(0, len(out), rate * 4):
        stop = min(start + rate * 4, len(out))
        control = np.interp(np.arange(start, stop), anchors, smoothed)
        out[start:stop] = (
            backing[start:stop] * 10 ** (-control[:, None] / 20) + voice[start:stop]
        )
    return out, {
        "active_seconds": float(active.sum()) * (rate // 4) / rate,
        "median_backing_minus_vocal_db": float(np.median(gap)) if gap.size else None,
        "maximum_backing_reduction_db": float(smoothed.max()),
        "processor": "broadband" if adaptive else "dry",
        "measure": "1–4.5 kHz energy, intelligibility requires listening",
    }


def _vocal_mix(
    backing, voice, rate, stems=None, *, adaptive=True, processor="selective"
):
    if processor not in ("selective", "broadband"):
        raise ValueError("Unknown vocal processor")
    if adaptive and processor == "selective":
        treated, evidence = make_space(backing, voice, rate)
        out = (treated + voice).astype(np.float32, copy=False)
        del treated
    else:
        out, evidence = _broadband_mix(backing, voice, rate, adaptive)
    peak = float(np.max(np.abs(out)))
    if peak < 1e-6:
        raise ValueError("Stem cancellation")
    if stems is not None:
        lead = np.broadcast_to(voice, out.shape).copy()
        bed = out - lead
        peak = max(peak, float(np.max(abs(lead))), float(np.max(abs(bed))))
    gain = min(1.0, 0.85 / peak)
    if stems is not None:
        stems.update(Lead=lead * gain, Backing=bed * gain)
    out *= gain
    return out, {**evidence, "bus_gain_db": db(gain)}


def _write(path, rate, x):
    peak = float(np.max(np.abs(x)))
    data = np.rint(x * (0.98 / max(0.98, peak)) * 2147483647).astype(np.int32)
    with path.open("xb") as stream:
        wavfile.write(stream, rate, data)


def _check_stems(folder, rate):
    files = [
        wavfile.read(folder / (name + ".wav"), mmap=True)
        for name in ("Lead", "Backing", "VocalMix")
    ]
    shape = files[-1][1].shape
    if any(
        sr != rate or samples.shape != shape or samples.dtype != np.int32
        for sr, samples in files
    ):
        raise ValueError("Stem format mismatch")
    residual = 0.0
    for offset in range(0, shape[0], rate):
        lead, bed, mix = (
            samples[offset : offset + rate].astype(np.int64) for _, samples in files
        )
        residual = max(residual, float(np.max(abs(lead + bed - mix))) / 2**31)
    if residual > 2e-7:
        raise ValueError("Lead and backing do not reconstruct the mix")
    return residual


def _matches_controls(actual, expected):
    if isinstance(expected, dict):
        return (
            isinstance(actual, dict)
            and actual.keys() == expected.keys()
            and all(_matches_controls(actual[k], v) for k, v in expected.items())
        )
    if isinstance(expected, list):
        return (
            isinstance(actual, list)
            and len(actual) == len(expected)
            and all(
                _matches_controls(a, b) for a, b in zip(actual, expected, strict=True)
            )
        )
    if isinstance(expected, float):
        return type(actual) in (int, float) and abs(actual - expected) <= 1e-6
    return type(actual) is type(expected) and actual == expected


def replay_vocal(folder, report):
    """Rebuild the proposed vocal balance from verified copies, never from the exported stems."""
    policy = report["preferences"]["vocal_policy"]
    if (
        policy.get("render_check") != 1
        or policy.get("deess_mode") != "level_aware"
        or policy.get("processor") != "selective"
        or policy.get("mode") not in ("adaptive", "dry")
    ):
        raise ValueError("Unsupported vocal replay policy")
    paths = verify_inputs(folder / "Inputs", report["input_backups"])
    rate, voice = _load(paths["vocal"])
    adaptive = policy["mode"] == "adaptive"
    if adaptive:
        voice, ess = deess(voice, rate, level_aware=True)
    else:
        ess = {"bypass_reason": "dry vocal chain", "peak_cut_db": 0}
    if not _matches_controls(report.get("deess"), ess):
        raise ValueError("De-essing evidence differs from input replay")
    sr, bed = _load(paths["source"])
    if sr != rate or len(bed) != len(voice):
        raise ValueError("Vocal replay inputs are misaligned")
    stems = {}
    mix, controls = _vocal_mix(bed, voice, rate, stems, adaptive=adaptive)
    del bed, voice
    if not _matches_controls(report.get("vocal"), controls):
        raise ValueError("Vocal balance controls differ from input replay")
    stems["VocalMix"] = mix
    errors = {}
    for name, expected in stems.items():
        path = folder / (name + ".wav")
        if path.resolve() != path or not path.is_file() or path.stat().st_nlink != 1:
            raise ValueError("Missing or linked vocal render")
        sr, samples = wavfile.read(path, mmap=True)
        if samples.ndim == 1:
            samples = samples[:, None]
        if sr != rate or samples.dtype != np.int32 or samples.shape != expected.shape:
            raise ValueError("Vocal replay format mismatch for " + name)
        error = 0.0
        for offset in range(0, len(mix), rate):
            section = slice(offset, offset + rate)
            delta = samples[section].astype(np.float64) / 2**31 - expected[section]
            error = max(error, float(np.max(abs(delta))))
        if error > 2e-7:
            raise ValueError(name + " differs from input replay")
        errors[path.name] = error
    return {
        "version": 1,
        "frames": len(mix),
        "sample_rate": rate,
        "channels": mix.shape[1],
        "maximum_sample_error": errors,
    }


def _compare_mix(folder, paths, selected, checkpoint, report):
    checkpoint("dry_sum")
    root = folder / "OriginalComparison"
    root.mkdir(mode=0o700)
    dry = root / "Dry.wav"
    rate, backing = _load(paths[0])
    _, voice = _load(paths[-1])
    if all("strongest_frame" in f for f in report["diagnosis"]["findings"]):
        checkpoint("recheck_stems")
        report["outcomes"] = stem_review(
            folder,
            report["diagnosis"],
            rate,
            backing,
            voice,
            report["vocal"]["bus_gain_db"],
        )
    samples = backing + voice
    del backing, voice
    peak = float(np.max(np.abs(samples)))
    if peak < 1e-6:
        raise ValueError("Dry sum cancels. Check vocal alignment and polarity")
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        raw = Path(tmp) / "sum.wav"
        _write(raw, rate, samples)
        del samples
        standard_pcm(raw, dry, inspect_audio(raw))
    return _compare_pair(root, dry, selected, checkpoint, db(min(1.0, 0.98 / peak)))


def _compare_pair(root, dry, selected, checkpoint, gain):
    checkpoint("whole_mix_check")
    check = release_check(str(dry), str(selected))
    a, b = check["source"], check["candidate"]
    events = compare_sections(dry, selected, b["lufs"] - a["lufs"], short_checks=True)
    if events:
        check["review"].append("Inspect local level or phase changes")
    if b["lra"] < a["lra"] - 2:
        check["review"].append("More than 2 LU of loudness range lost")
    if check["review"] and not check["failures"]:
        check["technical_status"] = "review"
    previews = matched_previews(
        root, dry, selected, (a, b), lambda stage: checkpoint("whole_" + stage)
    )
    return dict(
        check,
        previews=previews,
        events=events[:100],
        event_count=len(events),
        dry_gain_db=gain,
        listening_required=True,
    )


def diagnose_audio(source: str, vocal: str = "") -> dict:
    """Read an integer WAV mix or backing plus aligned isolated vocal. Return timestamped technical cues without rendering."""
    paths = [media(s) for s in ([source, vocal] if vocal else [source])]
    if vocal and paths[0].samefile(paths[1]):
        raise ValueError("Use separate backing and vocal")
    hashes = [digest(p) for p in paths]
    rate, mix = _load(paths[0])
    voice = None
    if vocal:
        vr, voice = _load(paths[1])
        if rate != vr:
            raise ValueError("Align sample rates")
    result = diagnose(mix, rate, voice)
    result["harmonic_map"] = analyse_harmony(mix, rate, "backing" if vocal else "mix")
    result["transition_map"] = analyse_transitions(
        mix, rate, "backing" if vocal else "mix"
    )
    if vocal:
        result["vocal_review"] = analyse_lead(voice, rate)
    if hashes != [digest(p) for p in paths]:
        raise ValueError("Inputs changed during diagnosis")
    return result


def production_pass(
    source: str,
    reference: str = "",
    vocal: str = "",
    target_lufs: float | None = None,
    vocal_chain: str = "",
    guide: str = "",
    harmony: dict | None = None,
    learn_mastering: bool = False,
) -> dict:
    """Run a technical production pass on a mix or on backing plus isolated aligned vocal.
    Supply vocal only when source contains no lead vocal. Optional local reference adds band statistics and matched listening previews.
    An aligned isolated guide enables review and, in adaptive mode, separate pitch and timing alternatives. It never enters the mix.
    Set vocal_chain dry to retain stem balance, adaptive to process, or learn to use personal trials.
    Optional harmony accepts key, bpm and direction above or below for a separate MIDI and vowel preview.
    Set learn_mastering to retain the premaster for dynamics you consistently reject in blind trials.
    Creates a versioned mix, playback checks, matched previews, measurements and local report.
    """
    if vocal_chain and not vocal:
        raise ValueError("vocal_chain requires isolated vocal")
    prefs = studio_preferences()
    if vocal:
        prefs = freeze_policy(prefs, vocal_chain)
    if learn_mastering:
        from listening import freeze_mastering

        prefs = freeze_mastering(prefs)
    return _produce(
        source,
        reference,
        vocal,
        target_lufs,
        None,
        preferences=prefs,
        guide=guide,
        harmony=harmony,
    )


def _produce(
    source,
    reference,
    vocal,
    target_lufs,
    existing,
    *,
    destination=None,
    checkpoint=lambda stage: None,
    preferences=None,
    baseline=None,
    mixer=None,
    arrangement=None,
    project_identity=None,
    save_review=None,
    save_hash=None,
    guide="",
    include_pitch=True,
    include_timing=True,
    include_context=True,
    include_hum=True,
    include_transition=True,
    include_repeats=True,
    sample_offsets=True,
    include_polarity=True,
    harmony=None,
    stem_bundle=None,
    room_origin=None,
):
    from vocal_harmony import harmony_request

    harmony = harmony_request(vocal, harmony)
    history = []
    hook = checkpoint

    def record(stage):
        hook(stage)
        history.append(
            {"stage": stage, "at": datetime.now(UTC).isoformat(timespec="milliseconds")}
        )

    checkpoint = record
    prefs = studio_preferences() if preferences is None else preferences
    target = target_lufs if target_lufs is not None else prefs.get("target_lufs", -16)
    if not -30 <= target <= -10:
        raise ValueError("Invalid loudness target")
    if bool(baseline) != (bool(mixer) + bool(arrangement)) or (
        baseline and (reference or vocal or existing)
    ):
        raise ValueError("Invalid project evidence")
    if guide and not vocal:
        raise ValueError("A guide requires a separate isolated vocal")
    inputs = (source, reference, guide, vocal, baseline)
    paths = [media(s) for s in inputs if s]
    if not source or len({(p.stat().st_dev, p.stat().st_ino) for p in paths}) != len(
        paths
    ):
        raise ValueError("Provide distinct sources")
    hashes = [digest(p) for p in paths]
    checkpoint("analysis")
    geometry = [_geometry(p) for p in paths]
    if guide and geometry[-2] != geometry[0]:
        raise ValueError("Align the guide with the backing and vocal")
    if vocal and geometry[0] != geometry[-1]:
        raise ValueError(
            "Use time-aligned vocal and backing at the same rate and length"
        )
    if destination is None:
        folder = Path(tempfile.mkdtemp(prefix="LGMS-Pass-", dir=paths[0].parent))
    else:
        folder = destination
        folder.mkdir(mode=0o700)
    checkpoint("backup_inputs")
    roles = [k for k, v in zip(ROLES, inputs, strict=True) if v]
    originals = dict(zip(roles, paths, strict=True))
    backup = dict(zip(roles, hashes, strict=True))
    copies = snapshot_inputs(folder, originals, backup)
    from revision_guard import backup_parent, checkpoint_origin

    if origin := checkpoint_origin(prefs):
        checkpoint("backup_parent_mix")
        backup_parent(folder, origin)
        if prior := origin.get("parent_bundle"):
            from stem_session import copy_bundle

            previous = media(origin["parent_session"])
            if (
                previous.name != "MixSession.json"
                or prior["session_sha256"] != origin["parent_session_sha256"]
            ):
                raise ValueError("Invalid previous editable session")
            copy_bundle(
                folder / "Revision", previous, prior, prior["mix_sha256"], checkpoint
            )
    if stem_bundle:
        from stem_session import copy_bundle

        copy_bundle(
            folder, originals["source"], stem_bundle, backup["source"], checkpoint
        )
    paths = list(copies.values())
    rate, mix = _load(paths[0])
    report = {
        "input_backups": backup,
        "input_sha256": hashes,
        "target_lufs": target,
        "release_approved": False,
        "priorities": [],
    }
    if stem_bundle:
        report["stem_bundle"] = stem_bundle
    if room_origin:
        from room_delivery import copy_room

        checkpoint("backup_room")
        report["room"] = copy_room(folder, room_origin, stem_bundle)
    if harmony:
        report["harmony_requested"] = harmony
    if vocal:
        checkpoint("vocal_balance")
        vr, voice = _load(paths[-1])
        if vr != rate or len(voice) != len(mix):
            raise ValueError(
                "Use time-aligned vocal and backing at the same rate and length"
            )
    checkpoint("diagnosis")
    report["diagnosis"] = diagnose(mix, rate, voice if vocal else None)
    checkpoint("harmonic_map")
    report["diagnosis"]["harmonic_map"] = analyse_harmony(
        mix, rate, "backing" if vocal else "mix"
    )
    checkpoint("transition_map")
    report["diagnosis"]["transition_map"] = analyse_transitions(
        mix,
        rate,
        "backing" if vocal else "mix",
        repeats=include_repeats,
        sample_offsets=sample_offsets,
    )
    if include_polarity and not baseline:
        from polarity import flagged

        report["polarity_requested"] = flagged(report["diagnosis"])
    if include_transition and not baseline:
        report["transition_requested"] = True
    if include_hum and not baseline:
        from hum_preview import candidates

        report["hum_requested"] = candidates(report["diagnosis"])
    if vocal:
        checkpoint("vocal_pitch")
        report["diagnosis"]["vocal_review"] = analyse_lead(
            voice, rate, _load(copies["guide"])[1] if guide else None
        )
        checkpoint("deess")
        adaptive = prefs.get("vocal_policy", {}).get("mode", "adaptive") == "adaptive"
        if guide and adaptive and include_pitch:
            report["pitch_requested"] = True
            report["timing_requested"] = include_timing
            report["context_requested"] = include_context
        if adaptive:
            voice, report["deess"] = deess(
                voice,
                rate,
                level_aware=prefs.get("vocal_policy", {}).get("deess_mode")
                == "level_aware",
            )
        else:
            report["deess"] = {"bypass_reason": "dry vocal chain", "peak_cut_db": 0}
        if adaptive and report["deess"].get("bypass_reason"):
            report["priorities"].append(
                f"Automatic de-essing bypassed due to {report['deess']['bypass_reason']}"
            )
        stems = {}
        processor = prefs.get("vocal_policy", {}).get("processor", "broadband")
        checkpoint("backing_" + processor if adaptive else "backing_dry")
        mix, report["vocal"] = _vocal_mix(
            mix, voice, rate, stems, adaptive=adaptive, processor=processor
        )
        del voice
        report["priorities"].append(
            "Audition lead definition against the backing during overlapping phrases"
        )
    report["mix"] = _levels(mix, rate)
    report["first_minute_estimates"] = {
        "key": tonality.estimate_key(mix[: rate * 60], rate),
        "tempo": rhythm.tempo(mix[: rate * 60], rate),
    }
    report["preferences"] = prefs
    sections = report["mix"]["sections"]
    losses = [s["start_s"] for s in sections if s["mono_change_db"] < -6]
    if losses:
        report["priorities"].append({"check_mono_at_seconds": losses})
    if len(sections) >= 4:
        changes = [
            (abs(a["rms_dbfs"] - b["rms_dbfs"]), b["start_s"])
            for a, b in itertools.pairwise(sections)
        ]
        report["contrast_checks"] = [
            {"at_seconds": t, "rms_change_db": round(d, 2)}
            for d, t in sorted(changes, reverse=True)[:3]
        ]
    if reference:
        checkpoint("reference")
        rr, ref = _load(paths[1])
        bands = _levels(ref, rr)["band_fraction"]
        del ref
        report["reference_delta_db"] = {
            k: round(10 * np.log10(max(1e-10, v) / max(1e-10, bands[k])), 2)
            for k, v in report["mix"]["band_fraction"].items()
            if min(v, bands[k]) > 1e-5
        }
        for key, value in report["reference_delta_db"].items():
            if abs(value) >= 4:
                report["priorities"].append(
                    {"audition_band": key, "relative_to_reference_db": value}
                )
    checkpoint("mix")
    if vocal:
        stem_mix = folder / "VocalMix.wav"
        _write(stem_mix, rate, mix)
        for name, samples in stems.items():
            _write(folder / (name + ".wav"), rate, samples)
        del samples, stems
        report["stem_files"] = ["Backing.wav", "Lead.wav"]
        report["stem_sum_max_error"] = _check_stems(folder, rate)
    else:
        stem_mix = paths[0]
    del mix
    result = (
        copy_review(folder, existing)
        if existing
        else _audition(str(stem_mix), target, folder / "Review", checkpoint,
                       mastering_policy=prefs.get("mastering_policy"))
    )
    if hashes != [digest(p) for p in originals.values()]:
        raise ValueError("An input changed. Discard this production pass")
    report["history"] = history
    if save_review:
        save_review(report, result)
    if existing:
        manifest = json.loads((Path(result["folder"]) / "Review.json").read_text())
        if manifest["source_sha256"] != hashes[0] or manifest[
            "selected_sha256"
        ] != digest(Path(result["folder"]) / result["selected_file"]):
            raise ValueError("Existing review files changed")
    return finish_delivery(
        folder,
        list(originals.values()),
        report,
        result,
        hook,
        mixer,
        arrangement,
        save_hash,
        project_identity=project_identity,
    )


def finish_delivery(
    folder,
    paths,
    report,
    result,
    hook,
    mixer=None,
    arrangement=None,
    save_hash=None,
    *,
    project_identity=None,
):
    """Finish a new or verified checkpointed production without re-running mastering."""
    hashes = report["input_sha256"]
    prefs = report["preferences"]
    vocal = "stem_files" in report
    baseline = mixer is not None or arrangement is not None

    def checkpoint(stage):
        hook(stage)
        report["history"].append(
            {"stage": stage, "at": datetime.now(UTC).isoformat(timespec="milliseconds")}
        )

    if report.get("recovered_from_master"):
        checkpoint("restored_master")
    originals = paths
    if "input_backups" in report:
        paths = list(verify_inputs(folder / "Inputs", report["input_backups"]).values())
    if vocal and "render_check" in prefs.get("vocal_policy", {}):
        checkpoint("replay_vocal")
        report["vocal_replay"] = replay_vocal(folder, report)
    checkpoint("playback")
    selected = Path(result["folder"]) / result["selected_file"]
    status = result["technical_status"]
    retained = selected
    if vocal or baseline:
        comparison = folder / "OriginalComparison"
        if baseline:
            checkpoint("pre_edit_baseline")
            comparison.mkdir(mode=0o700)
            original = comparison / "Baseline.wav"
            with original.open("xb") as output, paths[-1].open("rb") as audio:
                shutil.copyfileobj(audio, output)
            if digest(original) != hashes[-1]:
                raise ValueError("Baseline copy mismatch")
            if arrangement:
                report["arrangement"] = arrangement
            else:
                report["mixer"] = mixer
            check = _compare_pair(comparison, original, selected, checkpoint, 0.0)
        else:
            original = comparison / "Dry.wav"
            check = _compare_mix(folder, paths, selected, checkpoint, report)
            if report.get("outcomes", {}).get("alert_count"):
                check["review"].append(HOLD)
                if check["technical_status"] == "pass":
                    check["technical_status"] = "review"
        report["whole_mix"] = check
        if check["technical_status"] != "pass" or (baseline and status != "pass"):
            retained = original
            status = (
                "fail" if "fail" in (status, check["technical_status"]) else "review"
            )
            report["priorities"].extend(check["failures"] + check["review"])
    if not vocal and all(
        "strongest_frame" in f for f in report["diagnosis"]["findings"]
    ):
        checkpoint("recheck_mix")
        rate, length = _geometry(paths[0])
        report["outcomes"] = mix_review(selected, report["diagnosis"], rate, length)
    report["retained"] = str(retained)
    report["technical_status"] = status
    if (
        "parent_sha256" in prefs.get("vocal_revision", {})
        or prefs.get("stem_revision")
        or prefs.get("transition_revision")
    ):
        report["selected_sha256"] = digest(selected)
        from revision_guard import render_guard

        render_guard(folder, report, checkpoint)
        retained = Path(report["retained"])
        status = report["technical_status"]
    rate, final = _load(retained)
    mono = final.mean(axis=1)
    _write(folder / "Mono.wav", rate, mono)
    small = signal.sosfilt(
        signal.butter(3, [300, 4000], fs=rate, btype="bandpass", output="sos"), mono
    )
    _write(folder / "SmallSpeaker.wav", rate, small)
    _write(folder / "Quiet.wav", rate, final * 0.1)
    del mono, small
    checkpoint("playback_profiles")
    report["playback"] = render_checks(folder, final, rate, retained)
    del final
    if roles := report.get("polarity_requested"):
        from polarity import render_polarity, verify_polarity

        verify_inputs(folder / "Inputs", report["input_backups"])
        alternatives = {
            role: render_polarity(folder, role, checkpoint) for role in roles
        }
        verify_polarity(folder, report["input_backups"], roles, alternatives)
        report["polarity_previews"] = alternatives
    if report.get("transition_requested"):
        from transition_preview import render_transition, verify_transition

        record = report["diagnosis"]["transition_map"]
        hashes_by_role = report["input_backups"]
        verify_inputs(folder / "Inputs", hashes_by_role)
        preview = render_transition(folder, record, checkpoint)
        verify_transition(folder, hashes_by_role["source"], record, preview)
        report["transition_preview"] = preview
    if requested := report.get("hum_requested"):
        from hum_preview import render_hum, verify_hum

        checkpoint("hum_alternatives")
        verify_inputs(folder / "Inputs", report["input_backups"])
        report["hum_previews"] = {
            role: render_hum(folder, role, hz, checkpoint)
            for role, hz in requested.items()
        }
        verify_hum(folder, report["input_backups"], requested, report["hum_previews"])
    if report.get("harmony_requested"):
        from vocal_harmony import render_delivery

        report["harmony_preview"] = render_delivery(folder, report, checkpoint)
    if report.get("pitch_requested"):
        checkpoint("pitch_alternative")
        hashes_by_role = report["input_backups"]
        copies = verify_inputs(folder / "Inputs", hashes_by_role)
        report["pitch_preview"] = render_pitch(
            folder, copies, report["diagnosis"]["vocal_review"], checkpoint
        )
        verify_pitch(folder, hashes_by_role, report["pitch_preview"])
    if report.get("timing_requested"):
        checkpoint("timing_alternative")
        copies = verify_inputs(folder / "Inputs", report["input_backups"])
        report["timing_preview"] = render_timing(
            folder, copies, report["diagnosis"]["vocal_review"], checkpoint
        )
        verify_timing(folder, report["input_backups"], report["timing_preview"])
    if report.get("context_requested"):
        for kind in KINDS:
            edit = report.get(kind + "_preview", {})
            if edit.get("status") == "preview":
                edit["context"] = render_context(folder, kind, report, checkpoint)
                verify_context(folder, kind, report)
    if "reference" in report.get("input_backups", {}):
        report["reference_comparison"] = render_reference(
            folder,
            retained,
            folder / "Inputs" / "reference.wav",
            report["input_backups"]["reference"],
            checkpoint,
        )
    if "input_backups" in report:
        verify_inputs(folder / "Inputs", report["input_backups"])
    if hashes != [digest(p) for p in originals]:
        raise ValueError("An input changed. Discard this production pass")
    report.update(
        review=result,
        selected=str(selected),
        selected_sha256=digest(selected),
        checks={p.name: digest(p) for p in folder.glob("*.wav")},
    )
    if vocal:
        from stem_session import production_session

        checkpoint("stem_session")
        report["stem_session_sha256"] = production_session(folder)
        if retained == folder / "OriginalComparison" / "Dry.wav":
            from stem_session import save_dry_bundle

            checkpoint("retained_dry_session")
            report["dry_bundle"] = save_dry_bundle(retained.parent, paths[0], paths[-1])
    if project_identity is not None:
        from project_delivery import save_projects

        if not baseline:
            raise ValueError("GarageBand archive requires a project comparison")
        save_projects(folder, project_identity, checkpoint)
        report["project_identity"] = project_identity
    checkpoint("production_manifest")
    review_path = Path(result["folder"]) / "Review.json"
    review_hash = digest(review_path)
    review_data = json.loads(review_path.read_text())
    if "input_backups" in report:
        import change_history
        import cue_pairs

        clips, _ = cue_pairs.build(folder, report, review_data, write=True)
        if clips:
            report["listening_cues"] = clips

        report["change_history"] = change_history.write(folder, report, review_data)
    report["report_sha256"] = write_report(folder, report, review_data)
    if digest(review_path) != review_hash:
        raise ValueError("Review changed during delivery")
    report["review_sha256"] = review_hash
    if "input_backups" in report:
        report["delivery"] = inventory(folder, report)
    publish_manifest(folder, report, save_hash)
    return {
        "delivery": receipt(folder, report) if "delivery" in report else None,
        "folder": str(folder),
        "report": str(folder / "Report.html"),
        "input_backups": report.get("input_backups"),
        "selected": str(selected),
        "personal_hold": result.get("personal_hold", False),
        "technical_status": status,
        "retained": str(retained),
        "vocal_policy": prefs.get("vocal_policy"),
        "vocal": report.get("vocal"),
        "deess": report.get("deess"),
        "vocal_replay": report.get("vocal_replay"),
        "diagnosis": report["diagnosis"],
        "outcomes": report.get("outcomes"),
        "playback": report["playback"],
        "reference_comparison": report.get("reference_comparison"),
        "hum_previews": report.get("hum_previews", {}),
        "polarity_previews": report.get("polarity_previews", {}),
        "transition_preview": report.get("transition_preview"),
        "pitch_preview": report.get("pitch_preview"),
        "harmony_preview": report.get("harmony_preview"),
        "timing_preview": report.get("timing_preview"),
        "priorities": report["priorities"],
        "release_approved": False,
    }


def publish_manifest(folder, report, save_hash=None):
    from review import publish_record

    publish_record(folder / "Production.json", report, save_hash)
