"""Build a private Desktop plugin pointing to this local installation and probe stdio."""
import argparse
import asyncio
import json
import os
import sys
import shutil
import zipfile
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT = Path(__file__).resolve().parent


def package(folder):
    name = "lgms-studio"
    server = {"type": "stdio", "command": "python3",
              "args": [str(ROOT / "studio.py")]}
    manifest = {"$schema": "https://agent-plugins.org/schemas/1.0.0/plugin.schema.json",
                "name": name, "version": "0.2.1", "author": {"name": "LGMS"},
                "description": "Inspect GarageBand and edit verified working copies locally."}
    paths = [str(Path(sys.executable).parent)]
    for exe in ("node", "ffmpeg"):
        if location := shutil.which(exe):
            paths.append(str(Path(location).parent))
    paths.extend(["/opt/homebrew/bin", "/usr/local/bin", "/usr/bin", "/bin", "/usr/sbin", "/sbin"])
    server["env"] = {"PATH": os.pathsep.join(dict.fromkeys(paths))}
    if os.environ.get("LGMS_AUDIO_ROOT"):
        server["env"]["LGMS_AUDIO_ROOT"] = str(Path(os.environ["LGMS_AUDIO_ROOT"]).expanduser().resolve(strict=True))
    archive = folder / (name + ".zip")
    if archive.is_symlink():
        raise ValueError("Refusing plugin symlink")
    with zipfile.ZipFile(archive, "w") as z:
        z.writestr(name + "/plugin.json", json.dumps(manifest, indent=2))
        z.writestr(name + "/mcp.json", json.dumps({"$schema":"https://agent-plugins.org/schemas/1.0.0/mcp.schema.json", "mcpServers": {name: server}}, indent=2))
    return archive, server


async def probe(server, require_visualfart=False):
    async with stdio_client(StdioServerParameters(**server)) as streams:
        async with ClientSession(*streams) as client:
            await client.initialize()
            names = [t.name for t in (await client.list_tools()).tools]
            if "studio_catalogue" not in names:
                raise RuntimeError("Studio unavailable")
            result = await client.call_tool("studio_catalogue", {})
            if result.isError:
                raise RuntimeError("Discovery failed")
            data = result.structuredContent or json.loads(result.content[0].text)
            print("Studio tools:", len(names))
            for provider in sorted({row["route"].split(":")[0] for rows in data["groups"].values() for row in rows}):
                print(provider, sum(row["route"].startswith(provider + ":")
                                    for rows in data["groups"].values() for row in rows))
            if data["errors"] or not data["groups"]:
                raise RuntimeError(data["errors"] or "No upstream tools")
            check = await client.call_tool("studio_health", {"check_permissions": False})
            if check.isError:
                raise RuntimeError("Studio health probe failed")
            health = check.structuredContent or json.loads(check.content[0].text)
            if require_visualfart:
                absent = [name for name, status in health["visualfart"].items() if status == "missing"]
                if absent:
                    raise RuntimeError("Missing visualfart tools: " + ", ".join(absent))
                if health["visualfart"]["gb_check_permissions"] != "allowed":
                    raise RuntimeError("Permission probe is disabled in local configuration")
            return data


if __name__ == "__main__":
    import tempfile
    parser = argparse.ArgumentParser()
    parser.add_argument("--require-visualfart", action="store_true")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
        staged, server = package(Path(tmp))
        with zipfile.ZipFile(staged) as z:
            packaged = json.loads(z.read("lgms-studio/mcp.json"))["mcpServers"]["lgms-studio"]
        asyncio.run(probe(packaged, args.require_visualfart))
        archive = ROOT / staged.name
        if archive.is_symlink():
            raise ValueError("Refusing plugin symlink")
        staged.replace(archive)
    print("Desktop plugin:", archive)
