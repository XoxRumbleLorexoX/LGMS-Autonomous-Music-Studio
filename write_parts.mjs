// Only designated slots or verified onset fields in a private staging copy may change.
import {readFileSync, writeFileSync} from "node:fs";
import {parseProjectData, serializeProjectData} from "./band/projectdata.ts";
import {midiRegions, withMidiNotes} from "./band/midi.ts";
import {decodeNoteList, NOTE_ORIGIN} from "./band/notes.ts";
import {groupOf, REGION_ORIGIN} from "./band/audio.ts";
import {visibleTracks} from "./band/tracks.ts";
import {songLength} from "./band/song.ts";

function requireValue(condition, message) {
  if (!condition) {
    process.stderr.write(message);
    process.exit(3);
  }
}

const {region, layers, timing} = JSON.parse(readFileSync("plan.json","utf8"));
const raw = readFileSync(0);
const parsed = parseProjectData(new Uint8Array(raw));
requireValue(parsed.ok, "Unsupported ProjectData");
const original = parsed.value;
const regions = midiRegions(original);
const source = regions[region-1];
const tracks = visibleTracks(original);
const positions = [];
for (const record of original.records) {
  const p = Buffer.from(record.payload);
  if (record.tag !== "EvSq" || ![0x20,0x24].includes(p[0])) continue;
  requireValue((p.length-16)%80 === 0, "Unexpected placement layout");
  for (let i=0; i<p.length-16; i+=80) {
    requireValue([0x20,0x24].includes(p[i]), "Unknown placement type");
    const link = p.readUInt32LE(i+32);
    positions.push({
      group: p[i]===0x20 ? link*65536 : null,
      strip: p.readUInt32LE(i+16),
      track: p[i+20],
      tick: Number(p.readBigUInt64LE(i+4))-REGION_ORIGIN
    });
  }
}
function position(r) {
  const matches = positions.filter(p=>p.group===r.group);
  requireValue(matches.length===1 && matches[0].tick>=0, "Need one unambiguous placement per MIDI region");
  const found = matches[0];
  const track = tracks[found.track-1];
  requireValue(track?.kind==="instrument" && track.strip===found.strip && original.records.some(x=>x.tag==="Envi" &&
    groupOf(x.header)===track.strip*65536 && (x.payload[96]&128)), "Expected instrument tracks");
  return found;
}
requireValue(source, "Missing source region");
const anchor = position(source);
requireValue(anchor.tick+source.length<=songLength(original),"Chord region exceeds song");
const slots = [];
const usedStrips=new Set([anchor.strip]);
let project=original;
if (timing) {
  requireValue(Object.keys(layers).length===0 && timing.length===source.notes.length &&
    regions.filter(r=>r.noteRecord===source.noteRecord).length===1 &&
    original.records.filter(r=>r.tag==="EvSq" && groupOf(r.header)===source.group).length===1,
    "Shared or ambiguous timing source");
  const record=original.records[source.noteRecord];
  const payload=Buffer.from(record.payload);
  const tail=payload.subarray(-16);
  requireValue(tail.equals(Buffer.alloc(16)) ||
    tail.equals(Buffer.from("f1000000ffffff3f0000000000000000","hex")), "Unknown timing tail");
  let at=0, count=0, last=0;
  for (const event of decodeNoteList(payload)) {
    if (event.kind==="program" && at===0 && event.tick===0) {
      at+=16;
      continue;
    }
    requireValue(event.kind==="note", "Controllers, bends and unknown events are protected");
    const next=timing[count++];
    requireValue(next && Number.isSafeInteger(next.tick) && next.tick>=last &&
      next.tick+event.length<=source.length && event.length>0 && event.pitch<=127 &&
      event.velocity>0 && event.velocity<=127 &&
      ["length","pitch","velocity","channel"].every(k=>next[k]===event[k]),
      "Timing edits must preserve ordered note data");
    payload.writeUInt32LE(next.tick+NOTE_ORIGIN,at+4);
    last=next.tick;
    at+=32;
  }
  requireValue(at===payload.length-16 && count===timing.length, "Unexpected timing event layout");
  const records=original.records.slice();
  records[source.noteRecord]={...record,payload};
  project={...original,records};
  slots.push({part:"Timing",region,track:anchor.track,channel:source.channel,
              record:source.noteRecord,notes:timing});
}
for (const [part,notes] of Object.entries(layers)) {
  const candidates=regions.filter(r=>r.name==="LGMS "+part);
  requireValue(candidates.length===1,"Need exactly one LGMS "+part+" region");
  const r=candidates[0];
  const pos=position(r);
  requireValue(!usedStrips.has(pos.strip), "Use separate instrument strips");
  usedStrips.add(pos.strip);
  requireValue(r.record!==source.record && r.length===source.length && pos.tick===anchor.tick,
    "Align slot starts and lengths with the chord region");
  requireValue(pos.track!==anchor.track && positions.filter(p=>p.track===pos.track).length===1,
    "Use a dedicated instrument track for each slot");
  requireValue(regions.filter(m=>m.noteRecord===r.noteRecord).length===1 &&
    original.records.filter(x=>x.tag==="EvSq" && groupOf(x.header)===r.group).length===1,
    "Shared or ambiguous note list");
  const old=original.records[r.noteRecord].payload;
  const events=decodeNoteList(old);
  const tail=Buffer.from(old.slice(-16));
  requireValue(tail.equals(Buffer.from("f1000000ffffff3f0000000000000000","hex")) || tail.equals(Buffer.alloc(16)), "Unknown slot tail");
  requireValue(events.filter(e=>e.kind==="program").length<=1 &&
    events.every(e=>e.kind==="program" && e.tick===0 && e.program<=127 ||
    e.kind==="note" && e.pitch===60 && e.velocity===1 && e.tick===0 && e.channel===r.channel &&
    e.length>0 && e.length<=960) && r.notes.length<=1 &&
    old.length===16+events.length*16+r.notes.length*16,
    "Slot must be empty or contain only the designated marker. Controllers and bends are protected");
  const arranged=notes.map(n=>({...n,channel:r.channel})).sort((a,b)=>a.tick-b.tick || a.pitch-b.pitch);
  project=withMidiNotes(project,r,{program:r.program,length:r.length,notes:arranged});
  // Preserve the exact patch event (including its absence) and the saved trailer.
  // withMidiNotes always prepends a GM program, which could switch the instrument.
  const hasProgram = events.some(e=>e.kind==="program");
  requireValue(!hasProgram || events[0].kind==="program","Unexpected program position");
  const generated=project.records[r.noteRecord];
  const body=generated.payload.slice(16,-16);
  const prefix=hasProgram ? old.slice(0,16) : new Uint8Array();
  const payload=new Uint8Array(prefix.length+body.length+16);
  payload.set(prefix);
  payload.set(body,prefix.length);
  payload.set(tail,prefix.length+body.length);
  project.records[r.noteRecord]={...generated,payload};
  slots.push({part,region:regions.indexOf(r)+1,track:pos.track,channel:r.channel,record:r.noteRecord,notes:arranged});
}

const bytes=serializeProjectData(project);
const checked=parseProjectData(bytes);
requireValue(checked.ok && bytes.length<=16*1024*1024,"Invalid generated project");
const saved=midiRegions(checked.value);
const mask=new Set(slots.map(s=>s.record));
const restored={...checked.value,records:checked.value.records.map((r,i)=>mask.has(i)?original.records[i]:r)};
requireValue(raw.equals(Buffer.from(serializeProjectData(restored))),"Unexpected change outside designated slots");
for (const s of slots) {
  const r=saved[s.region-1];
  requireValue(r.notes.length===s.notes.length && r.notes.every((n,i)=>
    Object.keys(n).every(key=>n[key]===s.notes[i][key])), "Generated notes failed readback");
}
writeFileSync("candidate.bin",bytes,{flag:"wx"});
console.log(JSON.stringify({tick:anchor.tick,slots:slots.map(({notes,...s})=>({...s,count:notes.length}))}));
