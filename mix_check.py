"""Verify yuta's integer mixer controls using an independent read."""
import json


def parse_rows(reply):
    if reply.get("isError"):
        raise RuntimeError("Mixer unavailable. Check the working copy before retrying")
    rows = json.loads(reply["content"][0]["text"])
    if not isinstance(rows, list) or not rows:
        raise ValueError("No mixer rows")
    for number, row in enumerate(rows, 1):
        if (type(row.get("track")) is not int or row["track"] != number
                or not isinstance(row.get("name"), str) or not row["name"]
                or any(type(row.get(k)) is not int or not 0 <= row[k] <= limit
                       for k, limit in (("volume", 233), ("pan", 127)))):
            raise ValueError("Invalid mixer readback")
    return rows


async def checked_mix(arguments, send, check_document):
    changes = arguments.get("tracks")
    if set(arguments) != {"tracks"} or not isinstance(changes, list):
        raise ValueError("Provide a tracks array")
    query = {"tracks": []}
    before_reply = await send("yuta", "set_mix", query)
    before = parse_rows(before_reply)
    if not changes:
        return before_reply
    expected = [dict(row) for row in before]
    seen = set()
    for change in changes:
        if not isinstance(change, dict) or set(change) - {"track", "volume", "pan"}:
            raise ValueError("Unexpected mixer change")
        track = change.get("track")
        if (type(track) is not int or not 1 <= track <= len(before)
                or track in seen or len(change) < 2):
            raise ValueError("Each change needs one unique existing track and a control")
        seen.add(track)
        for key, limit in (("volume", 233), ("pan", 127)):
            if key in change and (type(change[key]) is not int or not 0 <= change[key] <= limit):
                raise ValueError("Invalid control value")
        expected[track-1].update(change)
    await check_document()
    reply = await send("yuta", "set_mix", arguments)
    if reply.get("isError"):
        raise RuntimeError("Mixer edit may be partial. Inspect the copy before retrying")
    await check_document()
    after = parse_rows(await send("yuta", "set_mix", query))
    if after != expected:
        raise RuntimeError("Mixer readback mismatch. Inspect the copy before retrying")
    return {"isError": False, "verified": True, "controls": [
        {key: row[key] for key in ("track", "volume", "pan")}
        for row in after if row["track"] in seen]}
