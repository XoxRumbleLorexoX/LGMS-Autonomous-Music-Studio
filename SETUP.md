# Mac setup and recovery

Use a fresh checkout of feature/mcp-federation in a permanent location. The installer generates absolute paths. If you already have local edits, use a separate folder. Confirm Python 3.11 or 3.12, Node 22.13 or later, npm, GarageBand and Apple Command Line Tools with Swift 6. Install FFmpeg with libmp3lame for audio rendering. With Homebrew available, missing dependencies can be installed with `brew install python@3.12 node@22 ffmpeg`. Put the installed Python and Node on PATH. Open GarageBand once, finish setup, save and close any open project.

## Installation

Review the vendored source, package locks and build scripts first. npm runs dependency scripts. No administrator privileges are needed by the studio. Run the following from the checkout in Terminal.

```bash
python3 --version
node --version
xcode-select -p
swift --version
ffmpeg -version
python3 fetch_upstreams.py
bash install-macos.sh --reviewed --edit-copies --svedki
```

The verifier checks 206 bundled source files against Git blob IDs. No cloning of example music is needed. Omit --svedki to skip Swift compilation for that provider. Omit --edit-copies to restrict the generated GarageBand controls to inspection and launch. Running without any flags installs the Python studio and bridge only. Existing provider entries and their approvals are preserved. If an existing provider needs rebuilding, back up providers.local.json and remove only that entry before reinstalling. A failed optional build can be diagnosed separately by running .venv/bin/python desktop.py. The base Python dependencies are version pinned. Transitive Python dependencies, optional analysis dependencies, OS and toolchain are not fully locked.

## ChatGPT Desktop

1. The installer builds lgms-studio.zip with plugin.json and mcp.json only. Inspect both with unzip -p if desired. It contains the absolute paths to this Mac's interpreter and server. Keep it private. Do not upload any project, WAV or provider settings.
2. In ChatGPT Plugins, use Add ZIP file if available for your account and import the generated plugin. If the import flow offers only an HTTPS URL, leave it blank. This package requires a client supporting local stdio. See [OpenAI plugin documentation](https://help.openai.com/en/articles/20001256-plugins-in-chatgpt). Account support and Desktop launch need local verification.
3. Open ChatGPT Desktop on this Mac, enable the plugin in a new conversation and ask “Call studio_catalogue. Report failed providers and allowed routes. Run visualfart:gb_check_permissions with empty arguments. Make no changes.” The local probe tests protocol discovery only. Verify this prompt separately in Desktop.
4. In System Settings → Privacy & Security, allow Accessibility for the trusted host that actually runs the server. Approve Automation for GarageBand and System Events when macOS asks. Relaunch the host after permission changes. Screenshot, microphone recording and network sample retrieval are excluded from the default approvals.
5. If local plugin import is unavailable, a separate local Codex client can test stdio using `codex mcp add lgms-studio -- "$PWD/.venv/bin/python" "$PWD/studio.py"`. This does not connect a browser chat to the Mac.

## First trial

Use a disposable saved, closed project inside ~/Music. For a smaller scope set LGMS_AUDIO_ROOT in the generated server env and keep all media inside that folder. Avoid cloud-synced folders and external project references. The host receives tool outputs including paths and track metadata. Do not request audio, screenshots, or raw file contents. No remote tunnel is needed.

* Call snapshot(project) to create Backup.band and Edit.band in a unique LGMS-Sessions folder. Only regular files and directories are supported. Content checks cover file bytes and relative paths, excluding filesystem metadata and external assets.
* Call run_route with route visualfart:gb_open_project, arguments {} and working set to the returned Edit.band path. The original must remain closed. The server checks the active path, and refuses edits when it cannot establish a unique match. If AppleScript does not expose a POSIX path on this version, leave editing disabled.
* Inspect gb_list_tracks and gb_get_tempo using the visualfart prefix. Use discover_tools for exact arguments. Check the selected track before changes. Try one reversible volume change, inspect it, save the copy with gb_save_project, then call verify_session. A changed hash proves bytes changed, not that the desired mix was achieved.
* Use gb_export_song for AIFF, MP3 or AAC. The UI can remember a different export directory. Verify the reported output before processing. For WAV analysis use a local PCM WAV bounce, or convert an AIFF export via `ffmpeg -n -i Mix.aiff Mix.wav`. Compare profile, loudness and compare_versions before and after render_audio. A target_lufs setting triggers up to three encode-and-measure attempts. Failure leaves no published master. Listen before accepting artistic changes.
* Never switch projects during commands or launch two controllers. UI focus can change after a check. Treat timeout or an unfinished actions.jsonl entry as an unknown outcome. Inspect GarageBand before retrying. Close the working document before restore_copy, which creates a fresh session from the backup. Never overwrite the source.

## Diagnostics

Run `.venv/bin/python -m unittest discover -v` and `.venv/bin/python desktop.py`. An FFmpeg skip means render tests did not run. If npm ci fails, check Node version, npm registry access and native build tools. If the host cannot locate an executable, regenerate the ZIP after correcting paths. Reinstall it after moving the checkout. If a tool is denied, check the explicit allowlist. Do not give blanket access. Reload the server after changes. A warning about the FastMCP lifespan annotation has been observed with successful Linux probes.

The source trees omit optional model downloads and demo media. Phantom uses AGPL-3.0 and was held for separate review. No root licence was found for garageband-mcp/garageband-mcp. Neither is bundled.
