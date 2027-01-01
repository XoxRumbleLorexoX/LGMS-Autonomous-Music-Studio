"""Build a private Desktop plugin pointing to this local installation and probe stdio."""
import argparse
import asyncio
import json
import os
import re
import sys
import shutil
import zipfile
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT = Path(__file__).resolve().parent


DEFAULT_NAME = "lgms-studio"


def package(folder, name=DEFAULT_NAME):
    if not re.fullmatch(r"lgms-studio(?:-[a-z0-9]+)*", name) or len(name) > 40:
        raise ValueError("Use lgms-studio or a short lowercase suffix such as lgms-studio-mac")
    server = {"type": "stdio", "command": "python3",
              "args": [str(ROOT / "studio.py")]}
    manifest = {"$schema": "https://agent-plugins.org/schemas/1.0.0/plugin.schema.json",
                "name": name, "version": "0.3.0", "author": {"name": "LGMS"},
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


async def diagnose(server, permissions=False, inventory=False):
    """Use local stdio. Include only counts and status by default."""
    async with asyncio.timeout(180):
        async with stdio_client(StdioServerParameters(**server)) as streams:
            async with ClientSession(*streams) as client:
                await client.initialize()
                names = sorted(t.name for t in (await client.list_tools()).tools)
                async def call(name, **args):
                    response = await client.call_tool(name, args)
                    if response.isError:
                        raise RuntimeError(name + " failed")
                    return response.structuredContent or json.loads(response.content[0].text)
                report = await call("studio_health", check_permissions=permissions)
                report["studio_tool_count"] = len(names)
                report["client"] = "local stdio diagnostic"
                if inventory:
                    catalogue = await call("studio_catalogue")
                    report["studio_tools"] = names
                    report["routes"] = {row["route"]: "allowed" if row["allowed"] else "disabled"
                                        for group in catalogue["groups"].values() for row in group}
                return report


if __name__ == "__main__":
    import tempfile
    parser = argparse.ArgumentParser()
    parser.add_argument("--plugin-name", default=DEFAULT_NAME,
                        help="Build a distinct local plugin identity, for example lgms-studio-mac")
    parser.add_argument("--require-visualfart", action="store_true")
    parser.add_argument("--diagnose", action="store_true", help="Check stdio without replacing the ZIP")
    parser.add_argument("--permissions", action="store_true", help="Check System Events and window access")
    parser.add_argument("--inventory", action="store_true", help="Include discovered and allowed routes")
    args = parser.parse_args()
    if args.diagnose or args.permissions or args.inventory:
        if args.require_visualfart or args.plugin_name != DEFAULT_NAME:
            parser.error("--require-visualfart and --plugin-name are for package builds only")
        with tempfile.TemporaryDirectory() as tmp:
            _, config = package(Path(tmp))
            report = asyncio.run(diagnose(config, args.permissions, args.inventory))
        print(json.dumps(report, indent=2))
        raise SystemExit(0)
    with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
        name = args.plugin_name
        staged, server = package(Path(tmp), name)
        with zipfile.ZipFile(staged) as z:
            manifest = json.loads(z.read(f"{name}/plugin.json"))
            servers = json.loads(z.read(f"{name}/mcp.json"))["mcpServers"]
            if manifest["name"] != name or servers != {name: server}:
                raise ValueError("Plugin name or server configuration mismatch")
            packaged = servers[name]
        asyncio.run(probe(packaged, args.require_visualfart))
        archive = ROOT / staged.name
        if archive.is_symlink():
            raise ValueError("Refusing plugin symlink")
        staged.replace(archive)
    print("Plugin name:", name)
    print("Desktop plugin:", archive)
