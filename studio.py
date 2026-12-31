"""Local, opt-in federation. Upstream tools are exposed via discovery and dispatch."""
import json
import os
import re
from pathlib import Path
from contextlib import asynccontextmanager
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.server.fastmcp import FastMCP
from audio_metrics import measure

ROOT = Path(__file__).resolve().parent
mcp = FastMCP("LGMS Autonomous Music Studio")
def providers():
    path = ROOT / "providers.local.json"
    return json.loads(path.read_text()) if path.exists() else {}

@asynccontextmanager
async def connect(provider):
    config = providers().get(provider)
    if not config:
        raise ValueError("Provider not locally configured")
    if not re.fullmatch(r"[a-zA-Z0-9_-]+", provider):
        raise ValueError("Invalid provider")
    async with stdio_client(StdioServerParameters(command=config["command"], args=config.get("args", []))) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            yield session

@mcp.tool()
def studio_status() -> dict:
    """List configured provider names and the upstream registry."""
    return {"configured": sorted(providers()), "registry": json.loads((ROOT / "upstreams.json").read_text())}

@mcp.tool()
async def discover_tools(provider: str) -> list:
    """Discover the actual schemas of tools offered by a locally configured provider."""
    async with connect(provider) as session:
        result = await session.list_tools()
        return [tool.model_dump(mode="json") for tool in result.tools]

@mcp.tool()
async def invoke_tool(provider: str, tool: str, arguments: dict) -> dict:
    """Invoke a locally allowlisted upstream tool. No automatic destructive operations."""
    config = providers().get(provider, {})
    if tool not in config.get("allowed_tools", []):
        raise ValueError("Tool is not locally allowlisted")
    async with connect(provider) as session:
        result = await session.call_tool(tool, arguments)
        return result.model_dump(mode="json")

@mcp.tool()
def analyze_wav(path: str) -> dict:
    """Measure a PCM WAV inside the configured local audio directory."""
    root = Path(os.environ.get("LGMS_AUDIO_ROOT", str(Path.home() / "Music"))).resolve()
    source = Path(path).expanduser().resolve()
    if not source.is_relative_to(root):
        raise ValueError("Audio path outside configured root")
    return measure(source)

@mcp.tool()
def normalize_wav(source: str, destination: str, target_db: float = -1.0) -> dict:
    """Create a new peak-normalized 16-bit PCM WAV; never overwrite."""
    from audio_processing import normalize
    root = Path(os.environ.get("LGMS_AUDIO_ROOT", str(Path.home() / "Music"))).resolve()
    src, dst = (Path(p).expanduser().resolve() for p in (source, destination))
    if not all(p.is_relative_to(root) for p in (src, dst)):
        raise ValueError("Audio path outside configured root")
    return normalize(src, dst, target_db)

@mcp.tool()
def generate_midi(notes: list[dict], destination: str, bpm: float = 120) -> dict:
    """Render MIDI notes with integer start and duration in ticks (480 per quarter), pitch, velocity and channel."""
    from composition import render
    root = Path(os.environ.get("LGMS_AUDIO_ROOT", str(Path.home() / "Music"))).resolve()
    dst = Path(destination).expanduser().resolve()
    if not dst.is_relative_to(root):
        raise ValueError("Output outside configured root")
    return render(notes, dst, bpm)

if __name__ == "__main__":
    mcp.run(transport="stdio")
