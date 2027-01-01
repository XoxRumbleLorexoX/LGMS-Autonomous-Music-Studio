"""Build the bundled Node providers. Never overwrite local approvals."""
import argparse
import json
import platform
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent
INSPECT = "gb_launch gb_check_permissions gb_list_tracks gb_get_tempo gb_list_smart_controls"
EDITS = """gb_open_project gb_close_project gb_save_project gb_play gb_stop gb_go_to_beginning gb_set_playhead
gb_toggle_cycle gb_toggle_metronome gb_toggle_count_in gb_undo gb_redo gb_select_track
gb_add_software_instrument_track gb_add_track gb_mute_selected_track gb_solo_selected_track
gb_play_note gb_play_chord gb_play_sequence gb_record_sequence gb_import_midi gb_record_imported gb_play_imported gb_imported_events gb_pitch_bend gb_send_cc
gb_all_notes_off gb_set_tempo gb_set_track_instrument gb_set_track_volume gb_set_track_pan
gb_set_master_volume gb_set_smart_control gb_export_song gb_search_loops gb_add_loop"""


def build(name, node, npm, edits):
    folder = ROOT / "vendor" / name
    subprocess.run([npm, "ci", "--include=dev", "--no-audit", "--no-fund"], cwd=folder, check=True)
    target = "build:native" if name == "svedki" else "build"
    subprocess.run([npm, "run", target], cwd=folder, check=True)
    args = {"visualfart": ["dist/index.js"], "yuta": ["dist/src/index.js"],
            "svedki": ["node_modules/tsx/dist/cli.mjs", "src/index.ts"]}[name]
    allowed = {"visualfart": INSPECT.split() + (EDITS.split() if edits else []),
               "yuta": ["garageband_status", "list_loop_categories", "search_loops"] + (["list_sounds", "set_sound", "set_mix",
                       "set_song", "add_track", "duplicate_track_settings"] if edits else []), "svedki": ["gb_system"]}
    return {"command": node, "cwd": str(folder),
            "args": [str((folder / arg).resolve(strict=True)) for arg in args],
            "allowed_tools": allowed[name]}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--reviewed", action="store_true")
    parser.add_argument("--edit-copies", action="store_true")
    parser.add_argument("--svedki", action="store_true")
    parser.add_argument("--rebuild-visualfart", action="store_true",
                        help="Refresh the bundled visualfart build, preserving configuration")
    parser.add_argument("--rebuild-yuta", action="store_true",
                        help="Recompile yuta without changing existing tool approvals")
    opts = parser.parse_args()
    if platform.system() != "Darwin" or not opts.reviewed:
        raise SystemExit("Review provider sources and dependencies on macOS before --reviewed")
    from fetch_upstreams import main as verify
    verify()
    node, npm = shutil.which("node"), shutil.which("npm")
    if not node or not npm or tuple(map(int, subprocess.check_output(
            [node, "-v"], text=True).strip().lstrip("v").split("."))) < (22, 13, 0):
        raise SystemExit("Node 22.13+ and npm required")
    dest = ROOT / "providers.local.json"
    existing = json.loads(dest.read_text()) if dest.exists() else {}
    names = ["visualfart", "yuta"] + (["svedki"] if opts.svedki else [])
    if opts.svedki:
        import sys
        subprocess.run([sys.executable, "-m", "pip", "install", "-r",
                        str(ROOT / "vendor/svedki/analysis/requirements.txt")], check=True)
    for name in names:
        if name in existing:
            if name == "yuta" and opts.rebuild_yuta:
                if existing[name].get("args") != [str(ROOT/"vendor/yuta/dist/src/index.js")]:
                    raise SystemExit("Existing yuta entry points to another installation")
                build(name, node, npm, False)
            if name == "visualfart" and opts.rebuild_visualfart:
                if existing[name].get("args") != [str(ROOT/"vendor/visualfart/dist/index.js")]:
                    raise SystemExit("Existing visualfart entry points to a different installation")
                build(name, node, npm, False)
            print("Preserved existing settings for", name)
            continue
        candidate = build(name, node, npm, opts.edit_copies)
        # Keep progress if a later optional provider cannot build.
        existing[name] = candidate
        if opts.edit_copies and name == "visualfart" and "extao15" not in existing:
            from federation import providers
            bridge = providers()["extao15"]
            bridge["allowed_tools"].extend(["garageband_set_track", "garageband_set_project_settings"])
            existing["extao15"] = bridge
        temp = dest.with_suffix(".json.tmp")
        with temp.open("x") as f:
            json.dump(existing, f, indent=2)
        temp.replace(dest)


if __name__ == "__main__":
    main()
