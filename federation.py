"""One stdio owner task per provider so MIDI state survives successive calls."""
import asyncio
import json
import re
import sys
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT = Path(__file__).resolve().parent
BRIDGE = ROOT / "vendor/extao15/garageband_mcp.py"
ALIAS = json.loads((ROOT / "upstream-lock.json").read_text())["aliases"]
POOL = {}


def providers():
    path = ROOT / "providers.local.json"
    config = json.loads(path.read_text()) if path.exists() else {}
    config.setdefault("extao15", {"command": sys.executable, "args": [str(BRIDGE)],
                                  "allowed_tools": ["garageband_validate_score_spec", "garageband_midi_info",
                                  "garageband_score_spec_to_midi", "garageband_score_to_midi",
                                  "garageband_tab_to_midi", "garageband_arrange_tab_to_midi",
                                  "garageband_list_tracks", "garageband_list_regions", "garageband_project_settings"]})
    return config


async def catalogue(session):
    seen, tools, cursor = set(), {}, None
    for _ in range(100):
        page = await session.list_tools(cursor=cursor)
        for tool in page.tools:
            tools[tool.name] = tool.model_dump(mode="json", exclude_none=True)
        cursor = page.nextCursor
        if not cursor:
            return list(tools.values())
        if cursor in seen:
            break
        seen.add(cursor)
    raise ValueError("Invalid pagination")


async def worker(config, queue):
    params = StdioServerParameters(command=config["command"], args=config.get("args", []),
                                   cwd=config.get("cwd"), env={"GB_MCP_PYTHON": sys.executable})
    async with stdio_client(params) as streams:
        async with ClientSession(*streams) as session:
            await session.initialize()
            while True:
                job = await queue.get()
                if job is None:
                    return
                result, tool, args = job
                if result.cancelled():
                    continue
                if tool is None:
                    value = await catalogue(session)
                else:
                    reply = await session.call_tool(tool, args)
                    value = reply.model_dump(mode="json", exclude_none=True)
                if not result.done():
                    result.set_result(value)


async def request(provider, tool=None, args=None):
    provider = ALIAS.get(provider, provider)
    config = providers().get(provider)
    if not config or not re.fullmatch(r"[a-zA-Z0-9_-]+", provider):
        raise ValueError("Unknown provider")
    if tool is not None and tool not in config.get("allowed_tools", []):
        raise ValueError("Tool is not locally allowlisted")
    if provider in POOL and POOL[provider][0] != config:
        raise ValueError("Restart studio after changing configuration")
    if provider not in POOL or POOL[provider][2].done():
        queue = asyncio.Queue()
        POOL[provider] = config, queue, asyncio.create_task(worker(config, queue))
    _, queue, task = POOL[provider]
    future = asyncio.get_running_loop().create_future()
    queue.put_nowait((future, tool, args))
    try:
        await asyncio.wait([future, task], timeout=600 if tool else 30,
                           return_when=asyncio.FIRST_COMPLETED)
        if future.done():
            return future.result()
        if task.done():
            task.result()
            raise RuntimeError("Provider disconnected")
        task.cancel()
        raise TimeoutError("Check project state before retrying")
    finally:
        future.cancel()


async def shutdown():
    tasks = []
    for _, queue, task in POOL.values():
        queue.put_nowait(None)
        tasks.append(task)
    POOL.clear()
    await asyncio.gather(*tasks, return_exceptions=True)
