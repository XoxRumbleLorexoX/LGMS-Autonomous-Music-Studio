"""Dependency-free Standard MIDI file generation."""
import struct
from pathlib import Path

def vlq(n):
    if not isinstance(n,int) or not 0 <= n <= 0xfffffff:
        raise ValueError("Invalid MIDI delta")
    out=[n & 127]
    while n >> 7:
        n >>= 7
        out.insert(0,(n & 127)|128)
    return bytes(out)

def render(notes, destination, bpm=120, *, ppq=480, end_tick=None):
    if type(ppq) is not int or not 1 <= ppq <= 32767:
        raise ValueError("Invalid MIDI resolution")
    if not 20 <= bpm <= 300:
        raise ValueError("Tempo out of range")
    events=[]
    for note in notes:
        start,duration,pitch,velocity,channel=(note[k] for k in ("start","duration","pitch","velocity","channel"))
        if not all(isinstance(x,int) for x in (start,duration,pitch,velocity,channel)) or start<0 or duration<=0 or not 0<=pitch<=127 or not 1<=velocity<=127 or not 0<=channel<=15:
            raise ValueError("Invalid note")
        events.extend([(start,1,bytes([0x90|channel,pitch,velocity])),(start+duration,0,bytes([0x80|channel,pitch,0]))])
    track=bytearray(b"\x00\xff\x51\x03"+round(60000000/bpm).to_bytes(3,"big"))
    previous=0
    for tick,_,event in sorted(events):
        track.extend(vlq(tick-previous)+event)
        previous=tick
    if end_tick is None:
        end_tick = previous
    if type(end_tick) is not int or end_tick < previous:
        raise ValueError("Invalid MIDI end tick")
    track.extend(vlq(end_tick - previous) + b"\xff\x2f\x00")
    data=b"MThd"+struct.pack(">IHHH",6,0,1,ppq)+b"MTrk"+struct.pack(">I",len(track))+track
    with Path(destination).open("xb") as f:
        f.write(data)
    return {"notes":len(notes),"ticks_per_quarter":ppq,"output":str(destination)}
