"""Build reviewed pinned sources on macOS; explicit execution opt-in."""
import argparse
import json
import platform
import shutil
import subprocess
import sys
from pathlib import Path
from fetch_upstreams import main as fetch

ROOT=Path(__file__).resolve().parent
def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--reviewed",action="store_true",help="Confirm upstream code and dependency scripts reviewed")
    args=parser.parse_args()
    if platform.system()!="Darwin":
        raise SystemExit("macOS required")
    if not args.reviewed:
        raise SystemExit("Review pinned source before running with --reviewed")
    node=shutil.which("node")
    npm=shutil.which("npm")
    if not node or not npm:
        raise SystemExit("Node 22.13+ and npm required")
    version=tuple(map(int,subprocess.check_output([node,"--version"],text=True).strip().lstrip("v").split(".")))
    if version<(22,13,0):
        raise SystemExit("Node 22.13+ required")
    config=ROOT/"providers.local.json"
    if config.exists():
        raise SystemExit("Existing provider config preserved; move it aside before setup")
    fetch()
    base=ROOT/"upstream-checkouts"
    providers={}
    for name,entry in [("visualfart","dist/index.js"),("yuta","dist/src/index.js"),("svedki",None)]:
        cwd=base/name
        subprocess.run([npm,"ci" if (cwd/"package-lock.json").exists() else "install"],cwd=cwd,check=True)
        if entry:
            subprocess.run([npm,"run","build"],cwd=cwd,check=True)
            command,args=node,[str(cwd/entry)]
        else:
            subprocess.run([npm,"run","build:native"],cwd=cwd,check=True)
            command,args=node,[str(cwd/"node_modules/tsx/dist/cli.mjs"),str(cwd/"src/index.ts")]
        providers[name]={"command":command,"args":args,"allowed_tools":[]}
    cwd=base/"extao15"
    venv=cwd/".venv"
    subprocess.run([sys.executable,"-m","venv",str(venv)],check=True)
    subprocess.run([str(venv/"bin/python"),"-m","pip","install",str(cwd)],check=True)
    providers["extao15"]={"command":str(venv/"bin/garageband-bridge-mcp"),"args":[],"allowed_tools":[]}
    with config.open("x") as f:
        json.dump(providers,f,indent=2)
    print("Providers configured. Discover tools and explicitly allowlist desired operations.")
if __name__=="__main__":
    main()
