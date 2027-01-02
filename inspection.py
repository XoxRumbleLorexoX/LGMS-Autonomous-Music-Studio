"""Offline metadata inspection of GarageBand and Logic packages, without opening the DAW."""
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from projects import local

SRC = Path(__file__).resolve().parent / "vendor/svedki/src"
MODULES = ["result"] + ["band/"+name for name in (
    "inspect", "files", "projectdata", "song", "tracks", "audio", "midi", "notes")]
ENTRY = """
import {readFileSync} from 'node:fs';
import {parseProjectData} from './band/projectdata.ts';
import {midiRegions} from './band/midi.ts';
import {visibleTracks} from './band/tracks.ts';
import {summarizeProjectData} from './band/inspect.ts';
const bytes = new Uint8Array(readFileSync(0));
const summary = summarizeProjectData(bytes);
if (!summary.ok || summary.value.bars < 0) process.exit(2);
const parsed = parseProjectData(bytes);
const {tempo, bars, audio, midi} = summary.value;
const tracks = visibleTracks(parsed.value);
const index = Number(process.argv[3]);
if (index) {
  const selected = midiRegions(parsed.value)[index-1];
  if (!selected || !selected.notes.length || selected.notes.length > 10000) process.exit(3);
  const maps = parsed.value.records.filter(r => r.tag === "EvSq" && r.payload[0] === 0x60);
  const tempo_changes = maps.length !== 1 || maps[0].payload.length >= 64;
  console.log(JSON.stringify({tempo, tempo_changes, length:selected.length, notes:selected.notes}));
  process.exitCode = 0;
} else {
if (process.argv[2] !== "names") for (const track of tracks) delete track.name;
console.log(JSON.stringify({tempo, bars_4_4_equivalent:bars, tracks,
  audio_regions:audio.length, midi_regions:midi.length,
  regions:midi.map((r,i)=>({index:i+1, notes:r.notes, bars_4_4_equivalent:r.bars})),
  midi_notes:midi.reduce((sum,region)=>sum+region.notes,0)}));
}
"""


def stage_reader(base):
    node = shutil.which("node")
    if not node:
        raise RuntimeError("Install Node 22.13+ to inspect project metadata")
    # Node strips types but cannot map the upstream .js imports to adjacent .ts sources.
    (base/"band").mkdir()
    (base/"package.json").write_text('{"type":"module"}')
    for module in MODULES:
        source = (SRC/(module+".ts")).read_text()
        (base/(module+".ts")).write_text(source.replace('.js"', '.ts"'))
    return node


def inspect_project(project: str, include_names: bool = False) -> dict:
    """Read saved .band or .logicx ProjectData. No media leaves the package. Track names opt-in."""
    return _read_saved(project, include_names, 0)


def _read_saved(project, include_names, region):
    package = local(project)
    if package.suffix.lower() not in (".band", ".logicx") or not package.is_dir():
        raise ValueError("Expected a GarageBand or Logic project package")
    data = package / "Alternatives/000/ProjectData"
    if data.resolve() != data or not data.is_file() or data.stat().st_size > 16*1024*1024:
        raise ValueError("Missing, linked or oversized ProjectData")
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        node = stage_reader(base)
        (base/"inspect.mjs").write_text(ENTRY)
        with data.open("rb") as stream:
            result = subprocess.run([node, "--experimental-strip-types", "inspect.mjs",
                                     "names" if include_names else "counts", str(region)], cwd=tmp, stdin=stream,
                                    capture_output=True, timeout=30)
        if result.returncode == 3:
            raise ValueError("Choose an existing MIDI region with 1–10000 notes")
        if result.returncode:
            raise ValueError("Unsupported ProjectData or Node runtime, check Node 22.13+")
        return json.loads(result.stdout)


def sound_inventory(query: str = "", limit: int = 100) -> dict:
    """Find installed Audio Unit bundles and preset filenames without loading plugins."""
    if not 1 <= limit <= 500:
        raise ValueError("Limit must be 1–500")
    found = []
    for library in (Path.home()/"Library", Path("/Library"), Path("/System/Library")):
        for kind, directory, suffix in (("unit", "Plug-Ins/Components", ".component"),
                                        ("preset", "Presets", ".aupreset")):
            root = library/"Audio"/directory
            if root.is_symlink():
                continue
            for folder, dirs, files in os.walk(root, followlinks=False):
                entries = dirs[:] if kind == "unit" else files
                dirs[:] = sorted(d for d in dirs if not d.endswith(".component"))
                for name in sorted(entries):
                    path = Path(folder)/name
                    if path.is_symlink() or not name.lower().endswith(suffix):
                        continue
                    relative = str(path.relative_to(root))
                    if query.casefold() in relative.casefold():
                        if len(found) == limit:
                            return {"items": found, "truncated": True}
                        found.append({"kind": kind, "name": relative})
    return {"items": found, "truncated": False}
