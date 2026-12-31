"""Fetch pinned upstream source locally without executing its code."""
import json
import subprocess
from pathlib import Path
ROOT=Path(__file__).resolve().parent
def main():
    lock=json.loads((ROOT/"upstream-lock.json").read_text())
    base=ROOT/"upstream-checkouts"
    base.mkdir(exist_ok=True)
    for item in lock["providers"]:
        dst=base/item["id"]
        url="https://github.com/"+item["repository"]+".git"
        if not dst.exists():
            subprocess.run(["git","clone","--no-checkout",url,str(dst)],check=True)
        origin=subprocess.check_output(["git","-C",str(dst),"remote","get-url","origin"],text=True).strip()
        if origin!=url:
            raise RuntimeError("Unexpected origin: "+str(dst))
        subprocess.run(["git","-C",str(dst),"fetch","origin",item["commit"]],check=True)
        subprocess.run(["git","-C",str(dst),"checkout","--detach",item["commit"]],check=True)
        print(item["id"],item["commit"])
if __name__=="__main__":
    main()
