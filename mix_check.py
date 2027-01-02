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


async def checked_mix(arguments, send, check_document, expected_rows=None):
    changes = arguments.get("tracks")
    if set(arguments) != {"tracks"} or not isinstance(changes, list):
        raise ValueError("Provide a tracks array")
    query = {"tracks": []}
    before_reply = await send("yuta", "set_mix", query)
    before = parse_rows(before_reply)
    if expected_rows is not None and before != expected_rows:
        raise RuntimeError("Mixer changed since baseline. No edit sent")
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


async def checked_track(tool, arguments, send, check_document, checkpoint):
    """Verify track identity and re-read all remaining names, faders and pan controls."""
    delete = tool == "delete_track"
    if not delete and tool != "duplicate_track_settings":
        raise ValueError("Unknown track action")
    number, name = arguments.get("track"), arguments.get("name")
    if (set(arguments) != {"track", "name"} or type(number) is not int or number < 1
            or not isinstance(name, str) or not name.strip()):
        raise ValueError("Provide a one-based track and exact name")
    async def read():
        return parse_rows(await send("yuta", "set_mix", {"tracks": []}))
    before = await read()
    if number > len(before) or before[number-1]["name"] != name:
        raise ValueError("Track identity mismatch")
    if delete and (len(before) == 1 or sum(row["name"] == name for row in before) != 1):
        raise ValueError("Refusing last track or ambiguous name")
    await check_document()
    version = await checkpoint()
    if await read() != before:
        raise RuntimeError("Mixer changed during checkpoint. No track command sent")
    await check_document()
    reply = await send("yuta", tool, {"track": number, "name": name})
    if reply.get("isError"):
        raise RuntimeError("Track command failed. Inspect the copy before retrying")
    await check_document()
    after = await read()
    def identity(rows):
        return [(r["name"], r["volume"], r["pan"]) for r in rows]
    if delete:
        expected = before[:number-1] + before[number:]
        matched = identity(after) == identity(expected)
    else:
        matched = (len(after) == len(before)+1 and
                   identity(after[:number]+after[number+1:]) == identity(before) and
                   all(after[number][k] == before[number-1][k] for k in ("volume", "pan")))
    if not matched:
        raise RuntimeError("Track readback mismatch. Inspect the copy before retrying")
    return {"isError": False, "track_count": len(after), "action": tool,
            "affected_track": number if delete else number+1,
            "verified_fields": ["row order", "volume", "pan"],
            "saved_checkpoint": version["version"]}
