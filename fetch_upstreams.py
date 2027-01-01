"""Check bundled upstream files against Git blob IDs. No network or checkout needed."""
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def main():
    lock = json.loads((ROOT/"upstream-lock.json").read_text())
    for item in lock["providers"]:
        base = ROOT / "vendor" / item["id"]
        for name, expected in item["blobs"].items():
            expected = item.get("local_overrides", {}).get(name, expected)
            path = base/name
            data = path.read_bytes()
            actual = hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()
            if path.is_symlink() or actual != expected:
                raise RuntimeError("Unexpected source: " + str(path))
        print(item["id"], item["commit"], len(item["blobs"]), "verified, local patches:", len(item.get("local_overrides", {})))


if __name__ == "__main__":
    main()
