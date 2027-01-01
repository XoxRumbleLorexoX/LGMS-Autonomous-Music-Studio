"""Privacy-limited diagnostics. Never open projects or return window names."""
import platform
import subprocess

AX_SCRIPT = '''
tell application "System Events"
    if not (exists application process "GarageBand") then return "stopped"
    tell application process "GarageBand"
        return (count of windows) as text
    end tell
end tell
'''


def window_probe():
    if platform.system() != "Darwin":
        return "requires macOS"
    try:
        result = subprocess.run(["/usr/bin/osascript", "-e", AX_SCRIPT], text=True,
                                capture_output=True, timeout=15, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        return "timeout"
    except OSError:
        return "osascript unavailable"
    if result.returncode:
        if "-1743" in result.stderr:
            return "check Automation for System Events"
        if "-25211" in result.stderr or "assistive access" in result.stderr.lower():
            return "check Accessibility"
        return "window query failed"
    value = result.stdout.strip()
    if value == "stopped":
        return "GarageBand stopped"
    if not value.isascii() or not value.isdecimal():
        return "unexpected response"
    return "window count readable" if int(value) else "no windows"


def permission_status(reply):
    text = "\n".join(block.get("text", "") for block in reply.get("content", []))
    if reply.get("isError"):
        return {"permission_probe": "failed"}
    if "Accessibility permission: granted" not in text:
        return {"permission_probe": "unrecognised response"}
    result = {"permission_probe": "System Events query succeeded"}
    if "GarageBand: installed" in text:
        result["garageband_found"] = True
    elif "GarageBand: NOT FOUND" in text:
        result["garageband_found"] = False
    if "GarageBand: running" in text:
        result["garageband_running"] = True
    elif "GarageBand: not running" in text:
        result["garageband_running"] = False
    return result
