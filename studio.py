"""Local, opt-in federation. Upstream tools are exposed via discovery and dispatch."""
import json
import re
from pathlib import Path
from contextlib import asynccontextmanager
from mcp.server.fastmcp import FastMCP
from audio_metrics import measure
from alignment import align_captures
from drift import drift_preview
from stem_export import export_session_stems, verify_exported_stems
from stem_session import mix_stems, verify_stem_session
from polarity import polarity_preview
from vocal_review import vocal_review
from vocal_harmony import vocal_harmony_preview
from pitch_preview import pitch_preview
from timing_preview import timing_preview
from hum_preview import hum_preview
from harmonic_map import harmonic_map
from structure import transition_map
from transition_preview import transition_preview
from editable import arrangement_copy, arrangement_pass, arrangement_preflight, verify_arrangement_copy
from timing_review import region_timing_review
from timing_alternative import region_timing_alternative
from timing_copy import region_timing_copy, verify_timing_copy
from accompaniment import ARRANGEMENT_MODES, project_sketch, region_arrangement

import asyncio
import time
from federation import ROOT, ALIAS, providers, request, shutdown
from projects import inspect_reaper, save_version, local, media, snapshot, verify_session, front, require_saved
from scores import CONVERSIONS, convert, arrange_notes, plan_sections, arrange_score
from bounce import master_bounce
from loops import export_loop
from dynamics import dynamic_eq, multiband_compress
from export_requests import checkpoint_audio, checkpoint_review, export_request_status, run_export
from room import convolution_reverb, room_comparison
from room_learning import room_preferences
from room_session import prepare_room_session
from release import release_check
from review import audition, _audition
from project_stop import checkpoint as project_checkpoint
from acceptance import acceptance_preflight, acceptance_status
from balance_learning import balance_preferences
from production import diagnose_audio, production_pass, _produce
from listening import freeze_mastering, transition_comparison, enqueue_transition_choice, stem_revision_comparison, enqueue_vocal_choice, vocal_revision_comparison, arrangement_preferences, blind_compare, blind_choice, listening_history, playback_feedback, mastering_comparison, mastering_preferences, mixer_comparison, vocal_comparison, vocal_edit_comparison, vocal_preferences
from input_copies import restore_inputs
from submissions import submission_status
from project_delivery import restore_delivery_project
from delivery_inventory import verify_delivery
from change_history import production_history
from jobs import (stem_balance_review, enqueue_stem_revision, queue_health, enqueue_review, enqueue_production, review_status, control_review, stop_reviews,
                  studio_preferences, save_preference, review_decision, review_result)
from mix_check import checked_mix, checked_track
from roundtrip import exclusive_session, mix_pass, project_pass_status, run_project_pass
from connectivity import permission_status, window_probe
from inspection import inspect_project, sound_inventory
from session_music import region_harmony, compare_session, new_from_template

def checkout_revision():
    """Read only the local LGMS commit. Source archives may have no Git history."""
    import subprocess
    if not (ROOT / ".git").exists():
        return None
    try:
        sha = subprocess.check_output(
            ["git", "-C", str(ROOT), "rev-parse", "--verify", "HEAD"],
            stderr=subprocess.DEVNULL, timeout=2, text=True,
        ).strip()
    except (OSError, subprocess.SubprocessError, UnicodeError):
        return None
    return sha if re.fullmatch(r"[0-9a-f]{40}(?:[0-9a-f]{24})?", sha) else None


STARTUP_REVISION = checkout_revision()


@asynccontextmanager
async def lifespan(server):
    try:
        yield {}
    finally:
        await shutdown()

mcp = FastMCP("LGMS Autonomous Music Studio", lifespan=lifespan)
mcp.tool()(snapshot)
mcp.tool()(submission_status)
mcp.tool()(region_harmony)
mcp.tool()(region_timing_review)
mcp.tool()(region_timing_alternative)
mcp.tool()(region_timing_copy)
mcp.tool()(verify_timing_copy)
mcp.tool()(region_arrangement)
mcp.tool()(arrangement_copy)
mcp.tool()(arrangement_preflight)
mcp.tool()(verify_arrangement_copy)
mcp.tool()(arrangement_preferences)
mcp.tool()(compare_session)
mcp.tool()(new_from_template)
mcp.tool()(master_bounce)
mcp.tool()(export_loop)
mcp.tool()(dynamic_eq)
mcp.tool()(multiband_compress)
mcp.tool()(convolution_reverb)
mcp.tool()(room_comparison)
mcp.tool()(room_preferences)
mcp.tool()(prepare_room_session)
mcp.tool()(release_check)
mcp.tool()(audition)
mcp.tool()(restore_delivery_project)
mcp.tool()(project_pass_status)
mcp.tool()(export_request_status)
mcp.tool()(acceptance_status)
mcp.tool()(acceptance_preflight)
mcp.tool()(diagnose_audio)
mcp.tool()(vocal_review)
mcp.tool()(vocal_harmony_preview)
mcp.tool()(pitch_preview)
mcp.tool()(timing_preview)
mcp.tool()(hum_preview)
mcp.tool()(harmonic_map)
mcp.tool()(transition_map)
mcp.tool()(transition_preview)
mcp.tool()(production_pass)
mcp.tool()(mix_stems)
mcp.tool()(enqueue_stem_revision)
mcp.tool()(stem_balance_review)
mcp.tool()(verify_stem_session)
mcp.tool()(export_session_stems)
mcp.tool()(verify_exported_stems)
mcp.tool()(align_captures)
mcp.tool()(drift_preview)
mcp.tool()(polarity_preview)
mcp.tool()(blind_compare)
mcp.tool()(blind_choice)
mcp.tool()(listening_history)
mcp.tool()(production_history)
mcp.tool()(playback_feedback)
mcp.tool()(mastering_comparison)
mcp.tool()(mastering_preferences)
mcp.tool()(mixer_comparison)
mcp.tool()(vocal_comparison)
mcp.tool()(vocal_edit_comparison)
mcp.tool()(enqueue_vocal_choice)
mcp.tool()(transition_comparison)
mcp.tool()(enqueue_transition_choice)
mcp.tool()(vocal_revision_comparison)
mcp.tool()(stem_revision_comparison)
mcp.tool()(balance_preferences)
mcp.tool()(vocal_preferences)
for action in (verify_delivery, restore_inputs, enqueue_review, enqueue_production, review_status, control_review, stop_reviews,
               studio_preferences, save_preference, review_decision, review_result):
    mcp.tool()(action)
mcp.tool()(save_version)
mcp.tool()(inspect_reaper)
mcp.tool()(inspect_project)
mcp.tool()(sound_inventory)
mcp.tool()(arrange_notes)
mcp.tool()(plan_sections)
mcp.tool()(arrange_score)
mcp.tool()(verify_session)
gate = asyncio.Lock()


@mcp.tool()
def list_projects() -> list[str]:
    """List top-level local GarageBand packages in Music and GarageBand."""
    return [str(p) for folder in (local(), local("GarageBand"))
            for p in sorted(folder.glob("*.band")) if p.is_dir() and not p.is_symlink()]


@mcp.tool()
def restore_copy(working: str) -> dict:
    """Recover a session backup to a fresh editing copy, leaving both versions intact."""
    work = local(working)
    if work.name != "Edit.band" or work.parent.parent != local("LGMS-Sessions"):
        raise ValueError("Unknown session")
    backup = work.parent / "Backup.band"
    from projects import fingerprint
    record = json.loads((work.parent / "snapshot.json").read_text())
    if backup.is_symlink() or fingerprint(backup) != record["sha256"]:
        raise ValueError("Backup changed")
    return snapshot(str(backup))


@mcp.tool()
def studio_status() -> dict:
    """List configured provider names and the upstream registry."""
    return {"configured": sorted(providers()), "registry": json.loads((ROOT / "upstreams.json").read_text())}

@mcp.tool()
async def discover_tools(provider: str) -> list:
    """Discover the actual schemas of tools offered by a locally configured provider."""
    return await request(provider)


@mcp.tool()
async def studio_catalogue() -> dict:
    """Group overlapping names and report unavailable providers separately."""
    groups, failures = {}, {}
    for name in sorted(providers()):
        try:
            for schema in await request(name):
                tool = schema["name"]
                group = re.sub(r"^(gb_|garageband_)", "", tool)
                groups.setdefault(group, []).append({
                    "route": name + ":" + tool,
                    "allowed": tool in providers()[name].get("allowed_tools", [])})
        except Exception as exc:
            failures[name] = type(exc).__name__
    return {"groups": groups, "errors": failures}


READ = {"visualfart": {"gb_check_permissions", "gb_list_tracks", "gb_get_tempo",
                       "gb_list_smart_controls", "gb_launch"},
        "yuta": {"garageband_status", "list_loop_categories", "search_loops"},
        "extao15": {"garageband_validate_score_spec", "garageband_list_tracks",
                    "garageband_list_regions", "garageband_project_settings"}}


@mcp.tool()
async def invoke_tool(provider: str, tool: str, arguments: dict, working: str = "") -> dict:
    """Invoke a local allowlisted operation. For edits supply the snapshot working path."""
    async with exclusive_session(gate):
        return await _dispatch(provider, tool, arguments, working)


async def _dispatch(provider, tool, arguments, working, *, expected_rows=None):
    """Caller holds gate for the entire interaction with GarageBand."""
    provider = ALIAS.get(provider, provider)
    if tool not in providers().get(provider, {}).get("allowed_tools", []):
        raise ValueError("Tool is not locally allowlisted")
    if provider == "extao15" and tool in CONVERSIONS:
        return await convert(tool, arguments)
    if provider == "extao15" and tool == "garageband_midi_info":
        midi = media(arguments["path"])
        if midi.suffix.lower() not in {".mid", ".midi"}:
            raise ValueError("MIDI required")
        return await request(provider, tool, {"path": str(midi)})
    if provider == "svedki" and tool == "gb_system":
        if arguments.get("command") not in ("doctor", "describe"):
            raise ValueError("Only doctor and describe are enabled")
        return await request(provider, tool, arguments)
    if tool in READ.get(provider, set()):
        return await request(provider, tool, arguments)
    work = local(working)
    await asyncio.to_thread(verify_session, str(work))
    opening = (provider, tool) == ("visualfart", "gb_open_project")
    current = await asyncio.to_thread(front)
    if opening:
        if current is not None:
            raise ValueError("Close existing projects before opening a copy")
        arguments = {"path": str(work)}
    elif current != work:
        raise ValueError("Active document does not match editing copy")
    closing = (provider, tool) == ("visualfart", "gb_close_project")
    if closing:
        if arguments.get("discardChanges"):
            raise ValueError("Discarding edits is disabled")
        arguments = {"discardChanges": False}
    if provider == "extao15" and tool == "garageband_set_track":
        index, rename = arguments.get("index"), arguments.get("rename")
        if type(index) is not int or index < 1 or not isinstance(rename, str) or not rename.strip():
            raise ValueError("Rename requires a track index and a new name")
        arguments = {"index": index, "rename": rename}
    if provider == "visualfart" and tool == "gb_import_midi":
        midi = media(arguments["path"])
        if (midi.suffix.lower() not in {".mid", ".midi"} or not midi.is_file()
                or midi.stat().st_size > 5 * 1024 * 1024):
            raise ValueError("Local MIDI file up to 5 MiB required")
        with midi.open("rb") as stream:
            if stream.read(4) != b"MThd":
                raise ValueError("Expected a Standard MIDI File")
        arguments = {"path": str(midi)}
    candidates = []
    if provider == "visualfart" and tool == "gb_export_song":
        import uuid
        stem = "Mix-" + uuid.uuid4().hex
        extensions = {"aiff": [".aif", ".aiff"], "aac": [".m4a"], "mp3": [".mp3"]}
        candidates = [work.parent/(stem+ext) for ext in extensions[arguments["format"]]]
        if any(p.exists() or p.is_symlink() for p in candidates):
            raise FileExistsError("Export name collision")
        arguments = {"filename": stem, "format": arguments["format"],
                     "directory": str(work.parent)}
    async def guarded_request(name, operation, args):
        await asyncio.to_thread(project_checkpoint, operation)
        return await request(name, operation, args)

    with (work.parent / "actions.jsonl").open("a") as log:
        def audit(state):
            print(json.dumps([time.time(), provider, tool, state]), file=log, flush=True)
        audit("started")
        if provider == "yuta" and tool in ("set_mix", "delete_track", "duplicate_track_settings"):
            async def check_document():
                await asyncio.to_thread(verify_session, str(work))
                if await asyncio.to_thread(front) != work:
                    raise RuntimeError("Active document changed during mixer operation")
                if tool == "delete_track":
                    await asyncio.to_thread(require_saved, work)
            async def checkpoint():
                import uuid
                return await asyncio.to_thread(save_version, str(work), "BeforeTrack-" + uuid.uuid4().hex)
            try:
                if tool == "set_mix":
                    result = await checked_mix(arguments, guarded_request, check_document, expected_rows)
                else:
                    result = await checked_track(tool, arguments, guarded_request, check_document, checkpoint)
            except Exception:
                audit("mix unverified")
                raise
        else:
            try:
                result = await guarded_request(provider, tool, arguments)
            except Exception:
                audit("unconfirmed")
                raise
        if not result.get("isError"):
            expected = None if closing else work
            if await asyncio.to_thread(front) != expected:
                audit("unverified")
                raise RuntimeError("Cannot verify the active document after operation")
        await asyncio.to_thread(verify_session, str(work))
        if (provider, tool) == ("visualfart", "gb_import_midi") and not result.get("isError"):
            result["destination"] = "provider memory"
            result["inserted_into_project"] = False
        if candidates and not result.get("isError"):
            found = [p for p in candidates if p.is_file() and not p.is_symlink() and p.stat().st_size]
            if len(found) != 1:
                audit("unverified location")
                raise RuntimeError("Check GarageBand’s last-used export folder for " + stem)
            result["confirmed_export"] = str(found[0])
        audit("error" if result.get("isError") else "returned")
        return result


def _project_arguments(arguments):
    # Keep signatures for requests recorded before the opt-in was available.
    if not arguments["learn_mastering"]:
        arguments.pop("learn_mastering")
    if not arguments.get("allow_arpeggios"):
        arguments.pop("allow_arpeggios", None)
    return arguments


async def _project_settings(target_lufs, learn_mastering):
    prefs = await asyncio.to_thread(studio_preferences)
    target = target_lufs if target_lufs is not None else prefs.get("target_lufs", -16)
    if not -30 <= target <= -10:
        raise ValueError("Choose -30 to -10 LUFS")
    if learn_mastering:
        prefs = await asyncio.to_thread(freeze_mastering, prefs)
    return target, prefs


@mcp.tool()
async def project_arrangement_pass(project: str, region: int, parts: list[str], feel: str = "sparse",
                                   target_lufs: float | None = None, request_id: str = "", learn_mastering: bool = False,
                                  allow_arpeggios: bool = False) -> dict:
    """Experimental Mac test on a closed disposable 4/4 .band with prepared LGMS slots.
    Create two protected copies, export baseline, save and reopen the arranged copy, export
    and queue a production comparison. Choose sparse, driving or swing. Leaves arranged copy open. No publication.
    Set allow_arpeggios to recognise repeated four-note figures in the chord region.
    Set learn_mastering to freeze personal dynamics preferences before opening any copy.
    Supply a unique request_id before starting. Exact retries return status only.
    """
    arguments = _project_arguments(locals().copy())

    async def start(bind):
        target, prefs = await _project_settings(target_lufs, learn_mastering)
        return await arrangement_pass(project, region, parts, feel, target, providers(), front, _dispatch,
                                      bind, prefs, allow_arpeggios)

    return await run_project_pass(gate, "arrangement", arguments, start)


@mcp.tool()
async def project_mix_pass(project: str, tracks: list[dict], target_lufs: float | None = None,
                           request_id: str = "", learn_mastering: bool = False) -> dict:
    """On a closed saved project, create verified copies, bounce baseline, apply explicit mixer settings,
    save, close, reopen, check and export, then queue WAV production. Leaves Edit.band open.
    Use one-based track numbers with volume 0–233 or pan 0–127. Test on disposable projects first.
    Set learn_mastering to freeze personal dynamics preferences before opening any copy.
    Supply a unique request_id before starting. Exact retries return status only.
    """
    arguments = _project_arguments(locals().copy())

    async def start(bind):
        target, prefs = await _project_settings(target_lufs, learn_mastering)
        return await mix_pass(project, tracks, target, providers(), front, _dispatch, bind, prefs)

    return await run_project_pass(gate, "mixer", arguments, start)


@mcp.tool()
async def project_audition(project: str, target_lufs: float = -16, request_id: str = "", learn_mastering: bool = False) -> dict:
    """With projects closed, back up, open only the duplicate and export its AIFF for local A/B.
    Leaves the editing copy open. Supply a unique request_id for status-only retries.
    Set learn_mastering to retain the premaster for disfavoured dynamics.
    """
    arguments = _project_arguments(locals().copy())

    async def start(receipt):
        target, prefs = await _project_settings(target_lufs, learn_mastering)
        return await _project_audition(project, target, receipt, prefs.get("mastering_policy"))

    return await run_export("project_audition", arguments, start)


async def _project_audition(project, target_lufs, receipt, mastering_policy=None):
    import shutil
    if not -30 <= target_lufs <= -10:
        raise ValueError("Choose -30 to -10 LUFS")
    if not all(shutil.which(t) for t in ("ffmpeg","ffprobe","node")):
        raise RuntimeError("Install FFmpeg, FFprobe and Node before starting")
    async with exclusive_session(gate):
        allowed = providers().get("visualfart", {}).get("allowed_tools", [])
        if not {"gb_open_project","gb_export_song"}.issubset(allowed):
            raise ValueError("Open and export must already be enabled")
        if await asyncio.to_thread(front) is not None:
            raise ValueError("Save and close existing projects first")
        if receipt:
            await asyncio.to_thread(receipt.check_unused)
        await asyncio.to_thread(project_checkpoint, "project snapshot")
        session = await asyncio.to_thread(snapshot, project)
        work = session["working"]
        metadata = await asyncio.to_thread(inspect_project, work)
        if receipt:
            await asyncio.to_thread(receipt.begin, work)
        opened = await _dispatch("visualfart", "gb_open_project", {}, work)
        if opened.get("isError"):
            raise RuntimeError("Open unconfirmed. Inspect the session before retrying")
        exported = await _dispatch("visualfart", "gb_export_song", {"format":"aiff"}, work)
        if exported.get("isError") or not exported.get("confirmed_export"):
            raise RuntimeError("Export unconfirmed. Inspect the session before retrying")
        if receipt:
            await asyncio.to_thread(receipt.save, "bounce_saved", [exported["confirmed_export"]])
    await asyncio.to_thread(project_checkpoint, "review input")
    result = await asyncio.to_thread(
        _audition, exported["confirmed_export"], target_lufs, None, project_checkpoint,
        mastering_policy=mastering_policy,
    )
    return {"working":work, "metadata":metadata, "audition":result,
            "session":await asyncio.to_thread(verify_session, work)}


@mcp.tool()
async def project_production_pass(project: str, reference: str = "", target_lufs: float | None = None,
                                  arrangement_key: str = "", chord_region: int = 0, feel: str = "sparse",
                                  request_id: str = "", learn_mastering: bool = False,
                                  allow_arpeggios: bool = False) -> dict:
    """Back up and audition a closed .band, then run playback and reference checks on its export.
    Opens only the duplicate. For confirmed fixed-tempo 4/4 projects set arrangement_key
    (e.g. C major) to add a separate MIDI sketch. chord_region is one-based or zero for
    automatic selection. Use sparse, driving, swing, compare, compare_swing, learn or learn_swing.
    Never imports or publishes.
    Set allow_arpeggios to recognise repeated four-note figures in the chord region.
    Set learn_mastering to freeze personal dynamics preferences before opening the duplicate.
    Supply a unique request_id for status-only retries.
    """
    arguments = _project_arguments(locals().copy())
    return await run_export("project_production_pass", arguments,
                            lambda receipt: _project_production(project, reference, target_lufs,
                                                                arrangement_key, chord_region, feel, receipt, learn_mastering, allow_arpeggios))


async def _project_production(project, reference, target_lufs, arrangement_key, chord_region, feel, receipt, learn_mastering, allow_arpeggios):
    if (chord_region < 0 or feel not in ARRANGEMENT_MODES
            or ((chord_region or allow_arpeggios or feel!="sparse") and not arrangement_key.strip())):
        raise ValueError("Choose an arrangement key, valid feel and nonnegative region")
    if reference and not media(reference).is_file():
        raise ValueError("Missing local WAV reference")
    target, prefs = await _project_settings(target_lufs, learn_mastering)
    result = await _project_audition(project, target, receipt, prefs.get("mastering_policy"))
    review = result["audition"]
    if receipt:
        await asyncio.to_thread(checkpoint_review, receipt, review, "review_saved")
    premaster = Path(review["folder"])/"Premaster.wav"
    result["production"] = await asyncio.to_thread(_produce, str(premaster), reference, "", target,
                                                   review, preferences=prefs, checkpoint=project_checkpoint)
    if receipt:
        await asyncio.to_thread(checkpoint_audio, receipt, result["production"])
    if arrangement_key.strip():
        await asyncio.to_thread(project_checkpoint, "arrangement sketch")
        result["arrangement"] = await project_sketch(result["working"],result["metadata"],
                                                      arrangement_key.strip(), chord_region, feel, allow_arpeggios)
    result["session"] = await asyncio.to_thread(verify_session,result["working"])
    return result


@mcp.tool()
async def export_master(working: str, target_lufs: float = -16, request_id: str = "",
                        learn_mastering: bool = False) -> dict:
    """Export a verified open editing copy as AIFF and evaluate a separate WAV.
    Inspect master.decision. A held trial saves a matched review but no final WAV.
    Opt into learn_mastering to hold processing you consistently rejected in blind tests.
    Supply a unique request_id for status-only retries.
    """
    arguments = _project_arguments(locals().copy())
    return await run_export("export_master", arguments,
                            lambda receipt: _export_master(working, target_lufs, receipt, learn_mastering))


async def _export_master(working, target_lufs, receipt, learn_mastering):
    import shutil
    if not -30 <= target_lufs <= -10:
        raise ValueError("Choose -30 to -10 LUFS")
    if not all(shutil.which(tool) for tool in ("ffprobe", "ffmpeg")):
        raise RuntimeError("Both FFmpeg and FFprobe are needed before export")
    work = local(working)
    async with exclusive_session(gate):
        if receipt:
            await asyncio.to_thread(receipt.begin, work)
        result = await _dispatch("visualfart", "gb_export_song", {"format": "aiff"}, str(work))
    if result.get("isError") or not result.get("confirmed_export"):
        raise RuntimeError("No confirmed session AIFF. Check GarageBand before retrying.")
    source = Path(result["confirmed_export"])
    if receipt:
        await asyncio.to_thread(receipt.save, "bounce_saved", [source])
    await asyncio.to_thread(project_checkpoint, "master input")
    destination = source.with_name(source.stem+"-master.wav")
    output = await asyncio.to_thread(master_bounce, str(source), str(destination), target_lufs,
                                     learn_mastering=learn_mastering)
    return {"bounce": str(source), "master": output, "session": await asyncio.to_thread(verify_session, str(work))}


@mcp.tool()
async def studio_health(check_permissions: bool = False, inventory: bool = False) -> dict:
    """Inspect worker, dependencies and routes in one call. Set inventory to list tool names. Optional Mac permission checks may prompt for Automation. Never opens projects or tests edits."""
    import shutil
    try:
        report = await studio_catalogue()
    except (OSError, ValueError, TypeError, AttributeError) as exc:
        report = {"groups": {}, "errors": {"configuration": type(exc).__name__}}
    routes = {row["route"]: row["allowed"] for group in report["groups"].values() for row in group}
    checks = ("gb_check_permissions", "gb_open_project", "gb_list_tracks", "gb_save_project",
              "gb_record_sequence", "gb_export_song")
    capabilities = {}
    for name in checks:
        key = "visualfart:" + name
        capabilities[name] = "missing" if key not in routes else "allowed" if routes[key] else "disabled"
    result = {"studio_connected": True, "provider_errors": report["errors"],
              "visualfart": capabilities, "permission_probe": "not run",
              "window_probe": "not run", "live_edits_verified": False,
              "route_counts": {}}
    current = await asyncio.to_thread(checkout_revision)
    result["startup_revision"] = STARTUP_REVISION
    result["checkout_revision"] = current
    from update_notice import status as update_status
    result["update_check"] = await asyncio.to_thread(update_status, current)
    result["restart_required"] = (STARTUP_REVISION != current
                                  if STARTUP_REVISION and current else None)
    result["worker"] = await asyncio.to_thread(queue_health)
    result["audio_executables_found"] = {key: bool(shutil.which(key)) for key in ("ffmpeg", "ffprobe")}
    tools = sorted(tool.name for tool in await mcp.list_tools())
    result["studio_tool_count"] = len(tools)
    if inventory:
        result["studio_tools"] = tools
        result["routes"] = {key: "allowed" if value else "disabled" for key, value in sorted(routes.items())}
    for route, allowed in routes.items():
        counts = result["route_counts"].setdefault(route.split(":")[0], {"discovered": 0, "allowed": 0})
        counts["discovered"] += 1
        counts["allowed"] += int(allowed)
    if check_permissions:
        if capabilities["gb_check_permissions"] != "allowed":
            result["permission_probe"] = capabilities["gb_check_permissions"]
        else:
            try:
                reply = await invoke_tool("visualfart", "gb_check_permissions", {})
                result.update(permission_status(reply))
            except Exception:
                result["permission_probe"] = "provider unavailable"
            if result.get("garageband_running"):
                result["window_probe"] = await asyncio.to_thread(window_probe)
    return result


@mcp.tool()
async def run_route(route: str, arguments: dict, working: str = "") -> dict:
    """Run a provider:tool route from studio_catalogue with the same approval checks."""
    provider, tool = route.split(":", 1)
    return await invoke_tool(provider, tool, arguments, working)


@mcp.tool()
def analyze_wav(path: str) -> dict:
    """Measure a PCM WAV inside the configured local audio directory."""
    return measure(media(path))

@mcp.tool()
def normalize_wav(source: str, destination: str, target_db: float = -1.0) -> dict:
    """Create a new peak-normalized 16-bit PCM WAV; never overwrite."""
    from audio_processing import normalize
    if media(destination).suffix.lower() != ".wav":
        raise ValueError("Choose a WAV output")
    return normalize(media(source), media(destination), target_db)

@mcp.tool()
def generate_midi(notes: list[dict], destination: str, bpm: float = 120) -> dict:
    """Render MIDI notes with integer start and duration in ticks (480 per quarter), pitch, velocity and channel."""
    from composition import render
    if media(destination).suffix.lower() not in {".mid", ".midi"}:
        raise ValueError("Choose a MIDI output")
    return render(notes, media(destination), bpm)

from engineering import pitch_trace, separate_components, duck_track, profile, compare_versions, loudness, render_audio, render_queue
for function in (pitch_trace, separate_components, duck_track, profile, compare_versions, loudness, render_audio, render_queue):
    mcp.tool()(function)

if __name__ == "__main__":
    mcp.run(transport="stdio")
