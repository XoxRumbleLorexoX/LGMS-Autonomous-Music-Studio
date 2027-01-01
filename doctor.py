"""Read-only machine checks. Standard library only, no recording or project access."""
import argparse
import json
import platform
import re
import shutil
import subprocess
import sys
from pathlib import Path


def output(*args):
    try:
        result = subprocess.run(args, capture_output=True, text=True, timeout=15,
                                stdin=subprocess.DEVNULL)
        return result.stdout + result.stderr if result.returncode == 0 else ""
    except (OSError, subprocess.TimeoutExpired):
        return ""


def version(text):
    match = re.search(r"\b[vV]?(\d+)\.(\d+)", text)
    return tuple(map(int, match.groups())) if match else (0, 0)


def inspect_machine():
    mac = platform.system() == "Darwin"
    tools = bool(mac and output("xcode-select", "-p").strip())
    node = version(output("node", "--version"))
    swift = version(output("swift", "--version")) if tools else (0, 0)
    encoders = output("ffmpeg", "-hide_banner", "-encoders")
    return {
        "macOS": mac,
        "python_3_11": sys.version_info >= (3, 11),
        "node_22_13": node >= (22, 13),
        "npm": bool(output("npm", "--version").strip()),
        "apple_command_line_tools": tools,
        "swift_6": swift >= (6, 0),
        "garageband": mac and Path("/Applications/GarageBand.app").is_dir(),
        "chatgpt_desktop": mac and any((root/"ChatGPT.app").is_dir() for root in
                                      (Path("/Applications"), Path.home()/"Applications")),
        "ffprobe": bool(shutil.which("ffprobe")),
        "ffmpeg": bool(shutil.which("ffmpeg") and encoders),
        "mp3_encoder": "libmp3lame" in encoders,
        "aac_encoder": bool(re.search(r"\s+aac\s", encoders)),
    }


def missing(report, full=False, swift=False):
    required = ["macOS", "python_3_11"]
    if full:
        required += ["node_22_13", "npm", "apple_command_line_tools"]
    if swift:
        required.append("swift_6")
    return [key for key in required if not report[key]]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--full", action="store_true")
    parser.add_argument("--svedki", action="store_true")
    args = parser.parse_args()
    report = inspect_machine()
    print(json.dumps(report, indent=2))
    failures = missing(report, args.full or args.svedki, args.svedki)
    if failures:
        raise SystemExit("Missing for selected build: " + ", ".join(failures))
    print("Build prerequisites found. App detection and audio codecs are separate checks.")


if __name__ == "__main__":
    main()
