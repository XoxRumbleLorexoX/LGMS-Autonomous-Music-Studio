# Mac setup and recovery

Use a fresh checkout of feature/mcp-federation in a permanent location. The installer generates absolute paths. If you already have local edits, use a separate folder. Confirm Python 3.11 or 3.12, Node 22.13 or later, npm, GarageBand and Apple Command Line Tools with Swift 6. Install FFmpeg with libmp3lame for audio rendering. With Homebrew available, missing dependencies can be installed with `brew install python@3.12 node@22 ffmpeg`. Put the installed Python and Node on PATH. Open GarageBand once, finish setup, save and close any open project.

## Start with a read-only check

In Terminal, from the checkout run `bash check-mac.sh --svedki`. Omit --svedki for just visualfart and yuta. This invokes version commands and checks installed apps, encoders and bundled files. It does not run npm dependency scripts, start any provider, open GarageBand or scan Music. macOS may prompt for developer tools. The check looks in standard application folders. A false app result can mean a nonstandard location. Missing encoders affect rendering, independently of the Node build.

If the shell has multiple Python versions, set LGMS_PYTHON to the absolute path of a compatible executable. The scripts look for python3.12 or python3.11 and for Homebrew Node 22 on Apple Silicon and Intel. These PATH changes last only for the setup process.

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

The verifier checks 206 bundled source files against Git blob IDs (201 unchanged upstream files and five locally patched files in visualfart and yuta). No cloning of example music is needed. Omit --svedki to skip Swift compilation for that provider. Omit --edit-copies to restrict the generated GarageBand controls to inspection and launch. Running without any flags installs the Python studio and bridge only. Existing provider entries and their approvals are preserved. If an existing provider needs rebuilding, back up providers.local.json and remove only that entry before reinstalling. A failed optional build can be diagnosed separately by running .venv/bin/python desktop.py. The base Python dependencies are version pinned. Transitive Python dependencies, optional analysis dependencies, OS and toolchain are not fully locked.

## Update an existing installation

Use the folder that contains your existing `studio.py`, `.venv` and local configuration. In Terminal type `cd` followed by a space, drag the folder from Finder into the window and press Return. Keep your usual `LGMS_AUDIO_ROOT` set if you use one. Finish current renders and quit the Desktop client.

```bash
git status --short --branch
git remote get-url origin
if [ -f jobs.py ]; then .venv/bin/python jobs.py --status; fi
```

Confirm the branch is `feature/mcp-federation` and origin is this repository. If there are local edits, preserve them before updating. For an installation downloaded as a source ZIP without Git, use a separate [fresh checkout](README.md#get-running-on-macos) and keep the old folder intact. Never share private configuration or an authenticated remote URL.

If `worker_locked` is true, wait for work to finish. To stop an idle worker, run `.venv/bin/python jobs.py --stop` and check `.venv/bin/python jobs.py --status` until the lock clears. Stop interrupts active processing and pauses queued work. Remember whether the stop was already in effect.

The installed ZIP launches the local `studio.py`. You can update the local code in place without uploading, renaming or reinstalling that ZIP. Keep the same directory, virtual environment and audio root.

**First update only** if the checkout predates update-macos.sh, get the updater from the development branch after the checks above.

```bash
test "$(git branch --show-current)" = feature/mcp-federation &&
test -z "$(git status --porcelain)" &&
git pull --ff-only origin feature/mcp-federation &&
bash update-macos.sh
```

**Subsequent updates** from that same folder, after the worker and Desktop checks above.

```bash
bash update-macos.sh
```

**Check for updates without installing** after you have installed the version that supports this option. Older shell scripts ignore arguments and can start an update. This guarded command checks for support first.

```bash
grep -Fq '"$@"' update-macos.sh && grep -q -- '"--check"' update_studio.py && bash update-macos.sh --check
```

The check reads the branch tip from origin and reports local changes. It can run while the worker is busy. Different commits can mean local development or diverged history. Only the full update checks whether a fast-forward is possible.

The updater refuses to overwrite ignored files such as local provider configuration during the merge. Once this version of the updater is installed, each subsequent update tests the exact fetched commit in a temporary Git checkout with a fresh Python environment, home and audio root. It verifies bundled sources, downloads binary wheels from PyPI, checks dependencies, runs Python tests and probes local stdio. This requires internet access and temporary disk space. Use only a trusted origin because the candidate runs as your user. The first update from an older installer still uses its previous checks.

If candidate validation fails, the installed checkout and Python environment stay in place. The updater checks for intervening edits again before the fast-forward. It then installs from the staged wheels offline, checks dependencies and repeats the local stdio probe with your installed configuration. It checks the current audio root's worker lock and takes the local GarageBand writer lock. Stop workers for other audio roots using this checkout before upgrading. The updater does not clear an emergency stop or update local approvals. It does not replace the plugin ZIP. Allow a few minutes for the tests.

Once this updater is installed, each update records both Git revisions and copies the installed `.venv` under the local Git directory before merging. Allow space for that copy in addition to the test environment and wheels. Use the installation's own Python environment on the same volume as the checkout. On a failed installation command the updater attempts to restore the previous local branch and environment. A failed environment is archived under the Git directory as `lgms-failed-…`. Keep it private. A nonzero exit still means the update failed even if recovery succeeded. Review the first error and verify the restored installation with `.venv/bin/python desktop.py --diagnose` before restarting Desktop.

After an interruption, keep Desktop and workers stopped. Check `git status --short --branch` and inspect the saved revisions in `$(git rev-parse --absolute-git-dir)/lgms-recovery/commits`. From the same installation folder and audio root use `bash update-macos.sh --recover` to restore a pending checkpoint. The launcher can use the checkpoint interpreter if the installed environment is missing. If the branch, tracked files or checkpoint layout changed, preserve local work and inspect the discrepancy before retrying. Incomplete copies or interruptions during Git index changes may need manual recovery. Recovery covers local source and the virtual environment only. It does not roll back provider rebuilds, application settings or project edits.

For a separate provider rebuild, review the bundled changes and use `source ./mac-env.sh && .venv/bin/python install_upstreams.py --reviewed --rebuild-visualfart --rebuild-yuta`. This runs npm scripts and may install missing providers. Existing approvals are retained.

Reopen ChatGPT Desktop and start a new conversation with your existing LGMS plugin enabled. Call studio_health with inventory=true. Compare `startup_revision` and `checkout_revision` with the updater’s installed source revision. If `restart_required` is true, fully quit Desktop and reopen it. A null value means the local commit could not be checked. These fields track Git commits only and do not check uncommitted changes or contact GitHub. Look for `production_history`, `verify_exported_stems`, `export_session_stems`, `mix_stems` and `verify_stem_session` in `studio_tools` for this revision. A successful Terminal check confirms the local checkout only. Regenerate the ZIP if the launcher, paths, environment or plugin metadata change. When the same plugin entry exists use Upload new version if available. Do not create a separate plugin for each code revision.

If you set the stop for this update, clear it with `.venv/bin/python jobs.py --reset-stop`. Leave any pre-existing emergency stop in place. Restart an authorised worker with `.venv/bin/python jobs.py --background`. Resume paused jobs individually.

## Plugin name already exists

Check the [OpenAI plugin guide](https://help.openai.com/en/articles/20001256-plugins-in-chatgpt) for your workspace. If lgms-studio is visible, open its details and use **Upload new version** where available with the standard lgms-studio.zip. Uninstalling and deleting have different effects. An unchanged installed plugin pointing to the same checkout may need only a client restart after a code update.

If the original entry is gone and Add ZIP still reports a duplicate, create a separate identity from your updated installation. Keep the same audio root. This command changes the ZIP folder, plugin manifest and MCP server key together. Renaming a ZIP in Finder leaves the manifest unchanged.

```bash
source ./mac-env.sh &&
.venv/bin/python desktop.py --plugin-name lgms-studio-mac &&
open -R "$PWD/lgms-studio-mac.zip"
```

In ChatGPT on the web, use **Plugins → Add ZIP file** where available and select the highlighted lgms-studio-mac.zip. Use the Desktop client on the Mac to run the local tools. Enable only one LGMS integration for a session. The alternate identity points to the same checkout and does not migrate approvals. Review any new prompts. If this name is already in use, check the workspace and existing plugin entries before trying another import. For future uploads to this entry use the same name.

## Repair a rejected ZIP

For “command must be a bare executable name or a contained ./ path”, regenerate the ZIP from version 0.2.1 or later. In the original installation folder on feature/mcp-federation, run the following. Stop if Git reports a conflict or a different branch. Preserve local changes.

```bash
test "$(git branch --show-current)" = feature/mcp-federation &&
git pull --ff-only &&
source ./mac-env.sh &&
.venv/bin/python desktop.py --require-visualfart &&
unzip -p lgms-studio.zip lgms-studio/mcp.json | grep '"command"' &&
open -R "$PWD/lgms-studio.zip"
```

Expect "command" to be "python3". Import the highlighted file. If discovery fails, do not import the old archive. For an intentionally Python-only setup, omit --require-visualfart. Rebuilding the ZIP alone does not update compiled GarageBand providers.

## When ChatGPT offers only Allow once

Allow once approves the current request. On ChatGPT web look in Settings → Plugins → the installed LGMS entry → Permission, or under Apps if that is what your account shows. OpenAI controls which options are available for each connection and action. See [Managing app permissions](https://help.openai.com/en/articles/20001495-managing-app-permissions-in-chatgpt). Rebuilding the ZIP cannot add a missing approval option. Keep macOS permissions and local provider approvals separate.

For one diagnostic request after updating LGMS and restarting the local server, ask the Desktop client:

> Call studio_health once with check_permissions=true and inventory=true. Summarise the worker state, available audio executables, provider errors, allowed and disabled routes and GarageBand permission checks. Do not open a project or execute any editing tools.

This retrieves the inventory without executing every tool. A macOS prompt may still appear. For an authorised local WAV job, enqueue_production submits the specified inputs for processing by the running worker. Separate requests to check results or change a job can still require approval.

## Separate Terminal checks from Desktop access

Run from the installation folder. This checks a freshly generated configuration in a temporary directory. It leaves your ZIP and projects alone. No project needs to be open. To test window access, start GarageBand and leave its project chooser visible with no project loaded.

```bash
source ./mac-env.sh &&
.venv/bin/python desktop.py --diagnose --permissions --inventory
```

Omit --permissions to avoid asking System Events and --inventory for a short report. Only share the summary if needed. This diagnostic prints JSON to stdout. Python and provider logs may contain local paths on stderr. A successful exit means a report was obtained. Inspect the individual fields.

| Result | Interpretation and action |
|---|---|
| studio_connected true | The local client reached the Python server. Test ChatGPT Desktop separately. |
| permission_probe missing | Check the visualfart provider entry, build and provider_errors. The Python-only setup lacks this provider. |
| permission_probe disabled | Check the local gb_check_permissions approval. Keep other approvals unchanged. |
| System Events query succeeded | The upstream process query succeeded or was cached. This alone cannot confirm window access. |
| garageband_running false | Start GarageBand manually, leave the chooser visible and retry. |
| window_probe no windows | The window query returned zero. Make a GarageBand window visible before testing live controls. |
| window count readable | The current host could count at least one GarageBand window. No editing action was tried. |
| check Automation for System Events or check Accessibility | Inspect Privacy & Security for the requesting host, then quit and reopen it. Terminal and Desktop may need separate grants. |
| worker | Shows the queue for this audio root, including counts, lock and emergency stop. An absent database may indicate a different root or a first run. |
| worker.heartbeat | Recent means a lock was held and the worker reported within 20 seconds. Stale can indicate long input verification or interruption. Unknown can mean an older worker. Inactive means no lock was observed. Never use the heartbeat alone to infer that audio processing succeeded. |
| audio_executables_found | FFmpeg and FFprobe discovery on the server PATH. Use a disposable render to test the codecs. |
| route_counts | Discovered means advertised by a provider. Allowed means enabled by local configuration. Session restrictions still apply. |

Open ChatGPT Desktop on the same Mac and call studio_health with check_permissions true there. Local MCP plugins are unavailable in the browser and mobile clients. If Terminal succeeds and Desktop cannot find the tool, verify the plugin is enabled, rebuild after any installation move and import the new ZIP. See [OpenAI plugin documentation](https://help.openai.com/en/articles/20001256-plugins-in-chatgpt).

## ChatGPT Desktop

1. The full installer verifies visualfart discovery and checks six expected routes before replacing the ZIP. A prior ZIP can remain after failure. Import only after a successful run. The installer builds lgms-studio.zip with plugin.json and mcp.json only. Inspect both with unzip -p if desired. The command is python3. PATH starts with the installation's interpreter directory, and the server script is an absolute argument. Keep it private. Do not upload any project, WAV or provider settings.
2. In ChatGPT Plugins, use Add ZIP file if available for your account and import the generated plugin. If the import flow offers only an HTTPS URL, leave it blank. This package requires a client supporting local stdio. See [OpenAI plugin documentation](https://help.openai.com/en/articles/20001256-plugins-in-chatgpt). Account support and Desktop launch need local verification.
3. Open ChatGPT Desktop on this Mac, enable the plugin in a new conversation and ask “Call studio_health with check_permissions true. Report missing and disabled tools and the permission check result. Make no changes.” Without check_permissions the health check runs discovery only. With it enabled, the provider checks System Events and application status. A successful query cannot prove that a particular GarageBand operation works. An allowed route means it is configured, not tested. Verify this prompt separately in Desktop.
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

Run `.venv/bin/python -m unittest discover -v` and `.venv/bin/python desktop.py`. An FFmpeg skip means render tests did not run. If npm ci fails, check Node version, npm registry access and native build tools. If the full installer says visualfart tools are missing, check providers.local.json and the visualfart build, then run .venv/bin/python desktop.py --require-visualfart. If the host cannot locate an executable, regenerate the ZIP after correcting paths. Reinstall it after moving the checkout. If a tool is denied, check the explicit allowlist. Do not give blanket access. Reload the server after changes. A warning about the FastMCP lifespan annotation has been observed with successful Linux probes.

The source trees omit optional model downloads and demo media. Phantom uses AGPL-3.0 and was held for separate review. No root licence was found for garageband-mcp/garageband-mcp. Neither is bundled.

## Offline inspection and arrangement

* Call inspect_project(project) on a saved .band or .logicx under the audio root. It parses only Alternatives/000/ProjectData, with a 16 MiB limit. It reports track kinds, first tempo and region counts. Set include_names only if you are comfortable sharing track names with the client. Bars are 4/4 equivalents. These upstream format assumptions were exercised with synthetic records only. Other versions may fail or give incomplete results. inspect_reaper reads top-level tempo and track/item counts from a text .rpp without following media paths.
* sound_inventory lists .component bundles and .aupreset names in standard Mac Audio directories. It does not instantiate plugins or enumerate all AUv3 apps.
* For a score, call plan_sections with section objects containing name, bars and optional repeat. Supply those sections to arrange_score with key, meter, bpm, a new .mid destination and parts. Each part has a name and clips mapping section names to lists of events. Each event specifies start and duration in quarter notes, plus pitch or pitches as MIDI integers. Optional program uses a zero-based GM index. Missing clips rest for the section. The key signature labels the file without transposing it. Inspect the reported marker positions and note count before importing.
* The edit profile adds extao15:garageband_set_track for renaming by index and extao15:garageband_set_project_settings for the LCD. These depend on visible UI controls. Confirm track identity before use and verify readback afterwards. Earlier provider configurations are preserved. A fresh install or explicit local allowlist changes are required for newly added controls.
* After saving, close only the editing copy with visualfart:gb_close_project and empty arguments. Discard is disabled. Use save_version(working, name) on the saved copy for a separate named .band package in its session. It never overwrites another version or captures unsaved UI state. Use verify_session to recheck source and backup.

## Export and master a copy

Install both FFmpeg and FFprobe. Older installations need to rebuild visualfart for the corrected export polling. After reviewing the changes, run `bash install-macos.sh --reviewed --rebuild-visualfart` from the existing checkout. It preserves existing approvals. Restart the local MCP host so it reloads the built server.

1. Save and close the original. Take a snapshot, open only its Edit.band and verify the intended arrangement. Keep GarageBand in focus.
2. Ask the studio to call export_master with that working path and an explicit target_lufs. It requests an AIFF with a new random name in the session folder, then checks that exactly one local .aif or .aiff appeared. The AIFF remains available for comparison. If macOS used the previous export folder, check it for the reported Mix identifier before retrying. Do not repeat the export blindly.
3. To master an existing standalone PCM AIFF or WAV under the audio root, call master_bounce with source, a new WAV destination and target_lufs. This works without an open project. Use mono or stereo, 8–192 kHz, 1 second to 20 minutes. Source and output are separate. The default of -16 LUFS is an audition setting.
4. The studio makes up to two loudness attempts in total, including the initial render. It checks decoded duration (10 ms tolerance), rate, channel count, final loudness (±0.5 LU), true peak (at most -1 dBTP) and the original file digest. It publishes a 24-bit PCM WAV only after these checks. A local volume supporting hard links is required. Compare by ear before accepting a master. The checks cannot establish creative quality or confirm the expected musical content.

The Linux test harness replaces only the live GarageBand export and front-document check with test doubles. FFmpeg, FFprobe, copy verification, decoding, metering and final publication run locally. A separate Node test exercises the patched polling function with a simulated clock. Real GarageBand export and Desktop operation await a Mac.

## Saved projects and local harmony layers

For a new project based on a saved local template, close the source and use new_from_template. Choose an empty template if you want silence. All regions, sounds and other template contents are retained. For an existing song use snapshot. Both return a verified backup and Edit.band. Keep that working path for subsequent calls.

1. Call inspect_project on the working copy. The regions array lists one-based MIDI region indexes in saved record order. These are independent of track numbers. Names are omitted by default.
2. To audition an additional part, call region_harmony with the working path, a region index, the confirmed key and a signed scale distance. For instance, tonic 0, mode major and steps 2 place each note a diatonic third above the supplied C-major material. Minor means natural minor. The tool declines chromatic notes, percussion channel 10 and overlapping notes of the same pitch and channel. It uses the first tempo and converts 960 ticks per quarter to 480. Velocity is reduced to 80 percent.
3. The tool creates a separate MIDI file alongside Edit.band after a local parser verifies the track and note counts. Timing starts at the region origin. Controllers, bends, project offsets, loops and tempo changes are excluded. The visualfart tool gb_import_midi parses local MIDI into provider memory. It does not insert a region into the open project. Playing and recording imported layers are separate operations. No microphone permission is implied. The tool returns a filename and summary, keeping note data local.
4. After saving and closing the copy, call compare_session. Each changed count, tempo or length is reported as [backup, working]. File content can change without these metrics changing. Compare the actual exports separately to assess the sound.

These workflows were exercised on synthetic ProjectData. Compatibility with specific GarageBand saves needs local testing.

## Test an editable arrangement copy

**Experimental. Use a disposable, saved and closed GarageBand project.** The parser and writer use assumptions about the binary ProjectData format. Synthetic Linux tests cover the saved bytes. They cannot prove that a specific GarageBand version will open, play or save the result. Keep private projects out of this trial.

For a starter with no private material, run the following from the installed checkout.

```bash
.venv/bin/python make_trial.py
```

The command writes **LGMS-Trial.mid** to the configured audio root (normally **~/Music**) and refuses to overwrite an existing file. Give it another filename ending in .mid to repeat the exercise. The file contains a four-bar chord exercise at 100 BPM and three quiet marker tracks. It does not launch GarageBand. Import the MIDI into a new disposable session on the Mac. Check the tempo and patch choices. Adjust the marker regions to span four bars without looping or stretching the notes. Confirm the region names and save as **Test.band** under the audio root. GarageBand’s interpretation of the starter has not been verified.

1. In a disposable fixed-tempo 4/4 session, make a block-chord region covering 1–32 bars with a whole-number tempo. Use `inspect_project` to identify its one-based saved MIDI region index. Track numbers and region indexes differ.
2. Prepare a separate software instrument track with the desired patch for each requested part. Give each track a single MIDI region that starts with the chords and has the same length. Name the **regions** exactly **LGMS Bass**, **LGMS Pluck** or **LGMS Drums**. Choose only the parts you need. The writer retains the existing instrument channel and program.
3. Use empty regions if the saved format retains them. If necessary put one disposable marker note at the region start, MIDI pitch 60, velocity 1 and duration at most one quarter note. The marker will be replaced in the new copy. Controllers, bends, additional notes, shared note lists, ambiguous placement and mismatched slots cause a refusal. Save and close the project.
4. Run `arrangement_preflight` with the project, chord region index, requested parts and either sparse or driving feel. This checks a temporary candidate without creating a session. If it fails, keep the project untouched and try the separate MIDI workflow below.
5. Run `arrangement_copy` with the same arguments to create a verified backup and a new **Edit.band**. The writer changes the named MIDI event lists in that copy. It checks the remaining binary records and other package files, then reads the notes back. Use `verify_arrangement_copy` on the returned working path to regenerate the expected data from **Backup.band**. This checks saved contents only. An incomplete session without **ArrangementCopy.json** needs inspection.
6. For the first Mac test, inspect the disposable copy in GarageBand. Confirm track positions, patches, lengths, notes, gaps, transitions and playback. A successful offline check alone gives no evidence about these live behaviours. Use `restore_copy` on the working path for a fresh copy of the backup.

Example for a prepared test session with the chords in saved MIDI region 1

> Run arrangement_preflight on Test.band with region 1, parts ["Bass", "Drums"] and feel "driving". If eligible, run arrangement_copy and verify_arrangement_copy. Give me the new working path and the number of notes on each changed track. Leave GarageBand closed.

### Combined Mac trial

After the disposable offline test, `project_arrangement_pass` takes the same project parameters and an optional target_lufs. It creates its own new sessions. Reserve space for four project copies plus audio outputs. Close open projects. The local visualfart allowlist must already permit opening, saving, closing and exporting. The tool checks the queue stop flag between commands.

The pass opens a separate baseline duplicate for the first export. It then opens, saves, closes and reopens the arranged copy, checks the package fingerprint and exports again. It leaves the arranged copy open. Changed package bytes, even metadata-only changes, stop this conservative check. Identical PCM or mismatched formats also block queue submission. Inspect **ArrangementPass.jsonl** before retrying. Never replay an uncertain edit.

The authorised local worker handles the queued audio comparison. Check `review_result` for the retained WAV and production report, then use `mixer_comparison` for a blind comparison of the baseline against the mastering selection. Retaining the baseline audio does not undo the separate editable project. Keep or restore the original if the arrangement is rejected. The offline receipt retains `garageband_verified=false`. Opening and exporting a project do not establish its musical quality.

## Compare accompaniment ideas

Start with a verified **Edit.band** copy. Choose a saved block-chord MIDI region from `inspect_project`. Use a fixed, whole-number tempo and 1–32 complete bars of 4/4. Confirm the meter yourself. The reader checks for multiple tempo points but cannot confirm the meter or interpret all tempo automation. Region timing starts at zero. The tool does not apply sustain pedals, bends, loops, track effects or arrangement offsets.

Run `region_arrangement` with the working path, one-based region, key signature such as `C major` and a feel. The key sets the MIDI signature. The notes in the region determine the accompaniment. The analyser looks for a stable major, minor or diminished triad or a dominant, major or minor seventh chord covering the middle three quarters of each beat. It skips unsupported beats. It follows the lowest chord tone for bass and omits new bass below an existing low part. Chord labels are interpretations. For example, sixth chords can resemble inverted sevenths.

| Feel | Result |
| --- | --- |
| `sparse` | Start with lighter percussion and fewer bass and plucked notes. Compare the guide with the added parts. |
| `driving` | Add more subdivisions and offbeat accents. Compare the guide with the added parts. |
| `compare` | Render both arrangements and randomise their order in a personal listening trial. |
| `learn` | Use a supported preference for the saved style, falling back to sparse when evidence is limited. |

**Backing.mid** contains only the new parts. In compare mode **Driving/Backing.mid** holds the second alternative. **Arrangement.json** records chord evidence, timestamps, MIDI events, fingerprints and trial details. Ignore incomplete folders without that manifest. The project stays unchanged. For MIDI alone, set `preview=false` with any feel except compare.

The local **Listen.html** player uses synthetic WAV guides matched within 0.2 LU. It cannot reproduce your GarageBand instruments. Keep the real listener’s answer private until they choose A, B, tie or neither. Record their explicit decision once with `blind_choice`. Use personal trials only for your own preferences. `arrangement_preferences` counts up to 12 recent comparisons of sparse against driving for the same style, excluding repeated project fingerprints, region data or decoded guide audio. The guide previews and MIDI are checked again before a choice is counted. A recommendation requires at least three wins and 75% of counted trials. No unanswered trial is a vote. These tests do not count towards GarageBand release acceptance.

For a combined pass on a disposable saved project, supply `arrangement_key` to `project_production_pass`. Set `chord_region` to a known index or leave it at zero. Automatic selection scans up to eight regions with 3–10,000 notes in saved order, requires at least 75% supported beats, and favours the largest number of supported beats. The export contains the existing project sound. The separate sketch is never imported automatically. When no region qualifies the audio result remains available.


## Verify a mix change

With a verified editing copy open and the yuta edit profile enabled, use run_route with route yuta:set_mix, the working path and arguments `{"tracks":[]}` to inspect current track names and controls. Names are returned to the client. Monitor the working copy and avoid interacting with GarageBand while it is changing. To set both sliders on track 1, example arguments are `{"tracks":[{"track":1,"volume":160,"pan":64}]}`. These are raw yuta values, volume 0–233 and pan 0–127, centre 64. Each track may occur once per request.

LGMS reads all sliders before the edit, checks the active document and backup, sends the change once and independently reads all sliders again. A verified result means the requested values and all untouched values matched at that instant. It does not establish how the mix sounds or whether it has been saved. A mismatch can mean a partial edit. Stop, inspect the copy and compare before any further change. There is no automatic retry or rollback. The Linux tests simulate the provider and macOS document lookup. Live slider behaviour is untested.

## Export a local loop

Use export_loop with a standalone 16, 24 or 32-bit integer PCM WAV under the audio root and a new WAV destination. At 120 BPM, start_beat 4, beats 8 and repeats 3 extracts from two seconds in and produces twelve seconds of audio. Beats are zero-based quarter notes at a fixed tempo. Repeat boundaries round cumulatively to the nearest frame, so successive passes may differ by one source frame. Check the seam by ear. No fades, tempo detection, Apple Loop metadata or catalogue downloads are applied. Output is limited to 20 minutes. The input and destination must be outside .band packages.

## Guarded track operations

Use a disposable working copy. Save it before any track operation. Stop playback and leave the GarageBand window alone during a call. The studio checkpoints the saved Edit.band on disk in a new BeforeTrack folder ending in .band. Unsaved changes are absent from that checkpoint. Ensure sufficient local storage for another full copy.

* For new installations the edit-copies profile includes yuta:duplicate_track_settings. For existing installations review the changes and run `bash install-macos.sh --reviewed --rebuild-yuta`. Existing approvals remain unchanged. To enable duplication add duplicate_track_settings to yuta.allowed_tools in providers.local.json alongside set_mix, then restart the studio. The provider compiles its Swift helper on first use.
* Read track names with yuta:set_mix using an empty tracks array. Use run_route with yuta:duplicate_track_settings, working and arguments such as `{"track":1,"name":"Piano"}` matching the current one-based index and exact name. This requests the English New Track With Duplicate Settings menu item. Musical regions are excluded. The checks verify one new row immediately below the source, matching volume and pan, and unchanged surrounding rows. Instrument and plug-in state are unverified.
* yuta:delete_track is excluded from every default profile. Only use it for explicit removal requests with that tool independently allowed locally. It requires set_mix, one saved project matching the working copy, a unique exact track name and at least two tracks. Unsupported modified-status queries block deletion. The upstream helper can accept the GarageBand delete dialog. Keep it disabled unless you want that behaviour.
* A failed call may have changed the working copy. Inspect its mixer and checkpoint before further edits. Neither operation retries or saves automatically. These are simulated checks on Linux. Swift compilation and live UI behaviour await macOS.

## Unattended local audio reviews

Start the worker deliberately from the installed folder. Keep LGMS_AUDIO_ROOT the same in Terminal and the Desktop plugin. The default is the current user's Music folder. Choose a private, non-synced local volume for the root and the queue. After reviewing the code, run

```bash
source ./mac-env.sh &&
.venv/bin/python jobs.py --background
```

The worker polls for authorised WAV and AIFF reviews. It runs separately from ChatGPT until stopped, logout or shutdown. By default, rerun the command after restarting the Mac. See [optional start at login](#optional-start-at-login) for a per-user alternative. Use --watch instead to run in the foreground or --once for one queued job. Only one worker can hold a queue lock. The lock indicates a process owns the queue, not that a particular job succeeded.

1. In Desktop ask LGMS to call enqueue_review with the local exported audio path and optional target_lufs. The tool fingerprints the file. An identical active request returns its existing job ID. Queueing an export does not allow project edits, recording or publishing.
2. Use review_status without arguments to see the last 25 jobs and worker lock. Pass job to inspect one job's history and output location. A queue state of complete means the manifest and output hashes verified. Inspect detail for pass, review or fail. No listening approval is implied.
3. Use control_review with job and action pause, resume or cancel. Pause waits for the next processing stage and can take a full render. An already finishing job may complete first. Cancellation can leave partial files in the job directory. Inspect those before starting another job.
4. Use stop_reviews or `.venv/bin/python jobs.py --stop` to stop this queue. This requests interruption of the active render process group, pauses queued jobs and blocks new submissions. Multi-stage GarageBand passes check the stop between commands and at processing checkpoints. A running provider call can finish. Independent synchronous tools are outside this mechanism. [Inspect an interrupted export](docs/export-recovery.md#emergency-stop). Check `.venv/bin/python jobs.py --status` until worker_locked is false. Only the local command `.venv/bin/python jobs.py --reset-stop` clears the latch. Restart the worker and explicitly resume wanted queued jobs.
5. After interruption, the worker checks the input fingerprints, target, report and output digests. Complete outputs are reconciled. Jobs interrupted before any output can [restart once](#restart-before-rendering). Queued production jobs can [resume delivery after mastering](#resume-delivery-after-mastering). Jobs without usable evidence need inspection. Transient source read errors get up to two retries.

The SQLite queue resides under ~/Library/Application Support/LGMS/Queues in a directory keyed by audio root. It includes paths, job states and optional listening notes. Keep this folder private. The render directory is created beside the input. The worker never requests microphone or GarageBand access. Review storage requires space for several copies.

Use save_preference for an explicitly stated style, instruments, avoid, vocal_chain or target_lufs value. Empty clears that key. A saved loudness target or vocal_chain setting applies when a new job omits that option. Style groups personal vocal trials. studio_preferences returns these values to the calling client. Use review_decision with a completed job, prefer_A, prefer_B or reject_both and a short reason. The choice remains in the local job history. It does not train a model or grant publication permission.

Use review_result with a completed job ID to verify the audio hashes and read the technical recommendation. See [selection and stopping rules](PRODUCTION_GOAL.md#automatic-technical-selection). The recommended file can be Premaster.wav even when Candidate.wav exists. A separate listening decision is needed before artistic acceptance.

### Hear each mastering attempt

Open the review folder for a new job. Check `selected_file` and `stop_reason` in Review.json. A compliant premaster needs no new render. Each actual render starts from the same premaster. A level correction counts towards the two-render limit.

| Files | Contents |
| --- | --- |
| Premaster.wav and Candidate.wav | Input to mastering and the last trial, even if rejected |
| A.wav and B.wav | Matched premaster and last trial |
| Earlier.wav, EarlierA.wav and EarlierB.wav | First trial and its matched pair, only when a second trial exists |

For a blind test, ask LGMS to call `mastering_comparison` with the completed job ID and `attempt=1` or `attempt=2`. Open Listen.html locally. Only use `blind_choice` after a listener responds. The tool checks the job and audio hashes before pairing. It declines missing attempts, unchanged sources, unequal frame counts and identical matched audio. Older jobs without per-render evidence can still use `blind_compare` on suitable exports. A preference does not override a technical hold.

## Optional update checks at login

From the permanent installation folder, inspect the job with `.venv/bin/python update_notice.py preview`. To opt in, run `.venv/bin/python update_notice.py enable` as your normal Mac user. This creates a separate user LaunchAgent for the next login and approximately once per day thereafter. It contacts the public GitHub branch over HTTPS without credentials, with a 20-second timeout. It sends no project files. The worker and its emergency stop are independent. This check cannot install software or restart Desktop.

To check immediately after enabling, run `.venv/bin/python update_notice.py login`. Read the local result with `.venv/bin/python update_notice.py status` or ask for `studio_health` and inspect `update_check`. Neither status request contacts GitHub. A `different` commit may mean local development or diverged history. Use the [normal updater](#update-an-existing-installation) to check eligibility. A cached result over 48 hours old reads `stale`. Check connectivity for `unavailable`. If the cache is missing, the status is `pending`.

Use `.venv/bin/python update_notice.py disable` to archive the configuration before moving the checkout. Already scheduled invocations check for the configuration before contacting GitHub. The installer leaves this option off. Actual macOS login scheduling still needs verification.

## Optional start at login

The local queue can start once when you log into your Mac. This is a development option awaiting a live Mac login test. The installer leaves it off. Only enable it from a trusted, permanent checkout. Future logins run the code in that checkout, including updates. No administrator privileges are needed. This option does not start ChatGPT, open GarageBand or change any tool permissions.

1. Confirm a manual worker can process a disposable export. Finish active work. Use the same private audio root as Desktop. Keep the volume mounted at login.
2. Inspect the proposed per-user LaunchAgent from the installation folder. Preview prints local paths. Keep these private.

```bash
source ./mac-env.sh &&
.venv/bin/python startup.py preview
```

3. Only if you want existing and future authorised queue jobs to run on login, enable the configuration locally.

```bash
.venv/bin/python startup.py enable &&
.venv/bin/python startup.py status
```

4. Check that the interpreter, script, FFmpeg search paths and audio root are correct. The file is `~/Library/LaunchAgents/studio.lgms.audio-queue.plist`. Status reports configuration only. macOS controls whether it may run. At your next normal login, run `.venv/bin/python jobs.py --status` from the same checkout with the same audio root. Look for `worker_locked` and use a disposable WAV to verify processing. A previously latched emergency stop prevents startup. The agent does not automatically relaunch after a stop or crash.

5. To opt out, run `.venv/bin/python startup.py disable` before moving the checkout or changing audio roots. This archives the configuration under `~/Library/Application Support/LGMS/Disabled` for future reference. A running worker can finish its current session. To halt it now, use the [queue stop controls](#unattended-local-audio-reviews). Enabling or disabling never resets the emergency stop.

If the queue did not start, check macOS background item permissions, confirm the root and executables are still present and review the stored configuration. Use the manual worker only when permitted and the queue is unlocked. The local script uses Apple's [per-user LaunchAgent mechanism](https://developer.apple.com/library/archive/documentation/MacOSX/Conceptual/BPSystemStartup/Chapters/CreatingLaunchdJobs.html).

## One-pass production checks

For a saved, closed disposable project, call project_production_pass with project and optional reference WAV and target_lufs. It uses project_audition once and reuses the measured export. The protected copy stays open. Do not rerun blindly after an interrupted export. This path checks the current arrangement. It does not write creative edits.

For a standalone integer PCM WAV, call production_pass with source. If source is an instrumental backing, you may supply a separate isolated vocal. Align their starts beforehand. Both must have identical sample rates and lengths. Keep each input between 16 and 192 kHz with one or two channels and at most 32 million channel samples, including any reference. The selected review file must fit the same bound. A stereo minute at 48 kHz uses 5.76 million channel samples. A reference is optional and must be an authorised local file.

The pass estimates tempo and key over the first minute, reports changes between eight-second energy windows and compares relative band power against the reference. Energy changes are cues for listening, not inferred verse or chorus labels. The [adaptive vocal chain](#make-room-for-the-lead) can reduce competing backing frequencies by up to 2.5 dB. This cannot assess pronunciation, correct tuning or isolate a voice from a stereo mix. Check the resulting balance by ear. Mono.wav, Quiet.wav and SmallSpeaker.wav provide mono, reduced-level and 300–4000 Hz limited-band checks. See [playback checks and listener notes](#playback-checks-and-listener-notes) for short previews under additional conditions. Production.json records the selection, measurements and output hashes. A failed pass may leave partial files. Treat a missing report as incomplete.

## Compare with a local reference

> Run `enqueue_production` on Mix.wav with Reference.wav as my local reference. When the job completes, check `review_result` and show me where to listen for differences in bass and vocal presence.

Open **Report.html** and find **Local reference comparison**. Play **ReferenceComparison/A.wav** for the retained audio and **B.wav** for the reference. For a held vocal revision, A uses the previous mix. For an initial vocal mix held by the full mix checks, A uses the original balance. The pre-master band table describes the processed mix and may differ from what was retained. Positive values indicate a higher fraction of energy in that band. The comparison never applies an EQ curve or changes the release decision.

LGMS adjusts gain downwards, measures both 24-bit WAVs again and checks that the integrated loudness gap is at most 0.2 LU and each true peak is at most −1 dBTP. Durations, rates and channel counts can differ between these two recordings. Pick comparable passages and keep device volume fixed. Local sections can differ in loudness. A silent reference yields an unavailable comparison. No listening vote is recorded.

The same option works with `production_pass`. New queued jobs verify source and preview hashes on retrieval and can recreate this pair after a verified mastering checkpoint. Earlier reports can contain band measurements alone. Keep the whole output folder local because it contains a copy of your reference.

## Check stereo cancellation in mono

> Run `polarity_preview` on Stereo.wav. Show the evidence for a possible channel inversion, give me the stereo and mono listening pairs and preserve the source.

Use a standalone 16–32 bit integer stereo PCM WAV at 16–192 kHz within the production size limit. LGMS verifies a local backup. When the result is `unchanged`, check `reason` in **Polarity.json**. A `preview` result gives you three ways to check the edit inside **Polarity-source**.

| Files | What to check |
| --- | --- |
| **A.wav** and **B.wav** | Stereo original and alternative matched within 0.2 LU. Check centre placement and width. |
| **MonoA.wav** and **MonoB.wav** | Original and alternative downmixed with the same fixed attenuation. Keep playback low and constant. A can be silent while B is clearly audible. |
| **Alternative.wav** | Full-length 32-bit integer copy with only the right channel inverted. Verification checks both channels and both mono files sample by sample. |

New WAV production jobs check inputs flagged for mono loss. See **Report.html** under Mono compatibility or `polarity_previews` in the result. **Polarity-source** covers the mix or backing and **Polarity-vocal** covers an isolated lead. The main mix and its technical holds stay unchanged. Existing jobs and project export comparisons skip the preview.

The tool requires at least two active seconds, consistently opposing channels with correlation at or below −0.95, at least 10 dB of mono loss and distinct alignment evidence at zero delay. Ambiguous periodic signals, changing polarity, weak evidence and unsafe peaks can prevent a preview. Even exact cancellation may be deliberate. Listen before using the alternative. This does not repair time drift or frequency-dependent phase shifts.

## Align two captures

Use `align_captures` for two simultaneous recordings of the **same performance**, such as a direct feed and a second capture of that feed. Do not use it to time a vocal against a backing track. Use equal-length mono or stereo PCM WAVs with matching channel counts and sample rates. The tool searches within 20 ms in up to twelve 250 ms windows. A positive delay means the second recording arrives later.

On consistent evidence the tool delays the earlier recording with silence, extends both files to preserve tails, checks decoded samples and remeasures the delay. Audition **First.wav** and **Second.wav** together before adopting the alternative. Some spacing between microphones is intentional. The tool leaves ambiguous offsets, changing delay, already aligned signals and reversed polarity alone. **Alignment.json** records the observations. Ignore incomplete folders without that file. No project is changed.

## Check for clock drift

> Run `drift_preview` on RecorderA.wav and RecorderB.wav. They captured the same signal at the same time. Use A as the timing reference. Show me the estimated drift, residual delay and matched listening pair. Keep both originals.

Use this for recordings that gradually slip out of sync, such as two digital recorders connected to the same source. Both WAVs must be local, at least five seconds long, almost equal in duration, with matching sample rates and channel counts. Use 16–32 bit integer PCM at 16–192 kHz with up to 32 million channel samples per input. For a constant delay, use [align_captures](#align-two-captures). Different performances, separate instruments or a vocal against a backing are unsuitable.

LGMS backs up both files, fits a straight line to the delays at 16 positions and checks 15 separate positions. A positive `drift_ppm` means the second capture falls progressively later. The fit requires an initial offset within 20 ms, at least four samples of accumulated drift and a rate difference no larger than 150 parts per million. It checks channel agreement, polarity and timing before rendering. A step change or unreliable evidence can leave the result `unchanged`.

With an `alternative` result, keep the folder and **Drift.json** together.

- **First.wav** preserves the first capture's samples with silence around them as needed. **Second.wav** resamples the second capture on the first clock. Both use a common start and length. Import them together at the same timeline position.
- **A.wav** combines the original captures at equal weight. **B.wav** combines the aligned captures. The two previews are matched within 0.2 LU when `listening.status` is `matched`. Use `blind_compare` on these two previews for a randomised listen.
- **validation_after** lists measurements from the decoded pair. Every accepted residual must be at most 0.75 sample. This is a sampled check. An edit or dropout between windows can still go undetected.

The tool leaves GarageBand and the existing mix unchanged. Check the start, middle and ending by ear before adopting a correction. Do not use incomplete folders without the final manifest.

## Verify an audio delivery

New production passes return a `delivery` receipt. For queued work use `review_result` after completion. Save the receipt’s `manifest_sha256` separately. Copy the entire production folder into another directory under your configured audio root. Keep the original until verification succeeds.

> Run verify_delivery on “Copies/Pass-01” using the expected_sha256 from my saved receipt. Tell me which mix was retained, where to find the premaster and whether the technical checks passed.

For a completed production with a saved worker hash, pass `job` to `verify_delivery`. Omit `folder` for the original delivery location or supply the new location under the same audio root. If you also pass `expected_sha256`, both hashes must agree. Check `worker_hash_checked` to confirm the queue match. The check covers the delivery and backed-up inputs, so `original_sources_checked` is false.

The tool checks the local `Production.json`, rebuilds the expected file list and checks each listed file’s SHA-256, size and WAV format where applicable. It works without reopening the original inputs. Without a job or expected hash, the check establishes internal consistency only. A checksum is not a signature. Extra files outside the inventory are ignored. Older runs without an inventory still need their original review workflow.

New vocal passes also rebuild the proposed balance from the backed-up lead and backing before delivery, including when resuming from a mastering checkpoint. Run `verify_delivery` to repeat this step after moving the folder. It rechecks the de-essing decision, backing controls and every channel of `Lead.wav`, `Backing.wav` and `VocalMix.wav`. Swapped stems can still sum to the same mix, so each file must match its own reconstruction within 0.0000002 of full scale. See `vocal_replay.maximum_sample_error` for the largest difference per file. Replay uses the local processing code and adds processing time. Older policies without a replay check retain their existing verification. This test does not judge musical quality or guarantee the proposed version won.

- Open `Report.html` for the production history. Follow `retained` in the receipt. A rejected `Review/Candidate.wav` may still exist for comparison. Technical checks never grant release approval.
- Keep the original GarageBand session and an independent backup. Check `editable_project_included` before relying on the delivery folder for project recovery. A second copy on the same disk cannot protect against disk failure.
- Keep the folder private. It includes input recordings and metadata with local paths. After moving it, use the relative paths in `delivery.files`. Moving a folder does not migrate the worker database or rebind old jobs.

## Restore an archived GarageBand project

New `project_mix_pass` and `project_arrangement_pass` jobs include two saved packages inside the delivery. Allow space for two additional project copies plus the audio renders. The worker checks available space before copying. The delivery contains private recordings. Keep it in local storage outside synced folders.

| Folder | Contents |
|---|---|
| `GarageBand/Backup.band` | Verified copy of the saved pre-edit project |
| `GarageBand/Edit.band` | Saved working copy behind the edited bounce |
| `Review/` | Separate mastering renders and listening previews |

Keep the receipt’s `manifest_sha256` separately. Copy the entire production folder. To recover on a fresh installation, place the folder inside the local audio root and ask LGMS to do the following.

> Run restore_delivery_project with folder "Moved/Pass-01", expected_sha256 from my saved receipt and version "retained". Return the new backup and working paths. Leave GarageBand closed.

On the original installation, use the completed `job` instead of the hash. Supply `folder` if you moved the delivery. The tool checks the delivery and both project fingerprints, then creates a new session containing a verified backup and a working copy. Reserve space for two copies of the chosen package. Open only the new working copy. Leave the archived packages unchanged.

- `retained` follows the audio decision. If LGMS held the pre-edit baseline, this selects the backup.
- `edited` recovers the proposed edit even if the baseline won.
- `original` starts again from the pre-edit backup.

The receipt records the package fingerprints, file counts and byte totals under `garageband.packages`. Verification covers file paths and contents. External instruments, plug-ins, linked media outside the packages and unsaved changes are outside that check. Audition a disposable restored copy on your Mac before trusting playback. The separate WAV master is not embedded in the project. Earlier jobs and audio-only passes have no archived GarageBand project.

## Recover production inputs

New production passes save byte-for-byte WAV copies in **Inputs/** before processing. The same folder may include an isolated vocal, guide take, local reference or pre-edit bounce. Reserve space for the input files as well as the mix, previews and recovery copies. Keep this folder private. A same-disk copy protects against edits but cannot protect against disk failure.

For a queued production, ask LGMS to run `restore_inputs` with the job ID. The tool checks each file against the hashes recorded at submission, then writes a fresh **LGMS-Restored-…/Inputs/** folder alongside the production. It works if the originals move or change and the production folder and queue still exist. It never overwrites the originals. If a backup fails verification, keep all files for inspection. A restored input does not change the old job’s result. Submit a new job for further work.

### Recover an editable mix from an archive

> Use restore_inputs for my completed production job with delivery_folder set to “Copies/Pass-01” and include_session enabled. Verify the retained session and tell me where to open the new copy.

When a job ID is supplied, archive recovery requires a completed job with a recorded worker hash. If the queue database is unavailable, omit the job ID and supply both `delivery_folder` and `expected_sha256`. Use the `manifest_sha256` for Production.json saved separately when the production finished. Recomputing a checksum from the folder you want to verify cannot establish that it is unchanged. If you supply both a job ID and a checksum, they must agree.

> Restore the delivery in Copies/Pass-01 with my previously saved Production.json checksum. Use restore_inputs with include_room and include_session enabled. Report which backups were restored and whether the worker record was checked.

LGMS checks the complete delivery before creating a new folder. Set `include_session` only for deliveries with a stem session. LGMS copies the retained session, its media and the pre-master mix to **Editable/**, then rebuilds and checks the mix. After a rejected revision, the editable session uses the previous balance. **Inputs/** still contains the submitted WAVs, which can include the rejected trial.

For deliveries prepared with `prepare_room_session` and queued directly, set `include_room=true` to restore **Room/** alongside **Inputs/**. The returned `room_files.source` is the unpadded take, while `files.source` is the submitted mix. The room folder also includes the backing, impulse response and matched A/B previews when available. Use `include_session=true` as well to recover the editable return track. These options are independent. The command rejects a requested room or editable session that the delivery lacks. A checksum-only recovery reports `worker_hash_checked=false`.

To continue editing, call `mix_stems` with the returned `session` and its `session_sha256` as `expected_sha256`. The old job stays attached to its original location. The recovered session contains LGMS mixer controls and audio. GarageBand regions, plug-ins and MIDI require the separate project backup.

For a direct `production_pass`, use the input links in **Report.html**, compare each file with its SHA-256 value and duplicate it before further work. Earlier jobs, standalone reviews and analysis-only calls have no registered input backups. For GarageBand project recovery use `restore_copy` on the working project. WAV copies contain audio only.

## How personal comparisons are checked

The vocal and arrangement preference tools replay eligible comparisons locally before using them. Keep the source renders, original A/B files, player and any associated MIDI. LGMS recreates the pair with the recorded random order, verifies the levels and file hashes, then checks that the decision stayed unchanged during the replay. New personal choices also have a separate checksum in SQLite. Replay requires FFmpeg, temporary storage and time. An unavailable file or a different decoder result can prevent a choice from counting.

The newest eligible choice wins when comparisons share either a recorded input or identical decoded audio, including an equivalent PCM export at a different bit depth. This cannot identify every re-encoding, alternate mix or related song. The search ends after 12 eligible choices. Counts reflect the rows examined.

| Result | Meaning |
| --- | --- |
| `trial_ids` | Comparisons used for this recommendation. |
| `unverified` | Comparisons skipped because evidence was missing, changed or could not be reproduced. |
| `repeated` | Comparisons skipped for reused inputs or decoded audio. |
| `legacy_unpinned` | Counted decisions that predate separate decision checksums. Their audio still passed replay. |

For a learned vocal mix, **Report.html** shows the selected treatment and whether the default was needed. Rechecking preferences only affects future choices. It does not revise a queued production, submit a vote or count as independent listening.

## Blind listening

Call blind_compare with first and second set to two aligned local PCM WAV or AIFF paths. Use identical sample rate, channel count and frame count. The tool checks those fields but cannot align content. It creates two new 24-bit listening files at matched integrated loudness in a private LGMS-Listen folder under the audio root. The original exports stay unchanged. Open the returned Listen.html locally or play A.wav and B.wav directly. Do not change device volume between versions.

Tell LGMS your choice and optionally a short reason. Call blind_choice once with trial, choice (A, B, tie or neither) and reason. Before saving the vote, LGMS rebuilds both previews from the local sources in the recorded random order. It checks the exact audio hashes, measured levels, gain settings and the 0.2 LU limit. New trials also pin the local player file. LGMS reveals the mapping after the choice is saved. Keep the original exports and the whole listening folder together until verification finishes. listening_history retrieves the last decisions. Pending history omits labels and levels. The mapping remains on the local machine in SQLite. This is single-blind listening, not tamper-proof research. Decisions do not grant release permission. The player does not upload media or save decisions.

## Retry a queue request after a disconnect

Give each intended submission a unique `request_id` before calling `enqueue_review`, `enqueue_production` or `prepare_room_session` with `queue_production=true`. Use 1–128 ASCII letters, digits, dots, underscores or hyphens starting with a letter or digit. Keep the ID and original arguments available across conversations. Avoid personal details in IDs.

> Queue Mix.wav with enqueue_production and request_id mix-2027-01-02-take-01. If the reply is lost, look up that ID with submission_status in the same audio root. Retry only with identical arguments and the same ID.

The queue saves the request and job together. A retry returns the recorded job even after cancellation, failure or completion. It does not resume or rerender the job, even if the file at the supplied path has since changed. Use a fresh ID for a deliberate new submission. Existing deduplication still applies to identical active jobs. Changing tools or arguments under a committed ID is rejected.

The ID is local to this audio root and queue database. If `submission_status` returns `found=false`, no matching job has committed there yet. If preparation is in progress, wait and retry with the same ID. An interruption before queue submission may leave a preparation folder. The retry can repeat preparation in a fresh folder. If an emergency stop is active, lookup still works and new submissions stay blocked. A replayed room response contains the paths from submission time. Verify the completed delivery before using those files.

## Queue a full audio production pass

Finish current work and stop the previous worker before upgrading. Restart from the updated checkout after checking --status and clearing a deliberate stop locally with --reset-stop. Use the same audio root in Terminal and Desktop.

Call enqueue_production with source, an optional reference WAV, an optional isolated vocal WAV and optional target_lufs. Source must be backing only if vocal is supplied. Use the same format and alignment constraints as production_pass. Live GarageBand windows and microphone recording are excluded. For an export from project_audition, use the Premaster.wav inside its review folder. The queued job freezes the input hashes, preferences and target. Each changed source or setting creates a distinct request. If replacing a queued input, cancel the old job explicitly.

Use review_status to see the job ID, stage and local output folder. The owner-started worker checks the inputs between stages. The stop, pause, resume and cancellation controls apply to these jobs too. An LGMS-Pass folder holds Production.json, the playback WAVs and an optional VocalMix.wav. Its Review subfolder holds the premaster, candidate, matched previews and Review.json. Use review_result to recheck the inputs, playback files and selection before relying on a complete result. Completion indicates verification of the files. Consult technical_status and listen before accepting a candidate.

To roll back, keep the input files and use the last verified version. Never copy results over originals. For a GarageBand session, close the working copy and use restore_copy with the working path to create another verified copy of the backup. Preserve incomplete directories for inspection. The worker never automatically repeats a live edit.

## Produce an editable stem session

> Use my LGMS MixSession.json as the source for enqueue_production. Check it against my saved session hash, keep the editable stems with the delivery, and verify the finished folder. Tell me which mix was retained and whether the stems reproduce the input.

Use a session created by [mix_stems](#edit-a-local-stem-mix) or the **MixSession.json** in a vocal production folder. The command accepts an optional reference WAV and target loudness. For a specific revision, supply `expected_session_sha256` from the original session or production receipt. The following example uses a relative path under the local audio root.

```json
{
  "source": "My mix/MixSession.json",
  "reference": "Reference.wav",
  "target_lufs": -16
}
```

The worker uses the saved balance and automation. To change them first, call `mix_stems` with the session and your edits, then queue the version it returns. Use the separate backing and vocal workflow for pitch, timing or harmony options.

1. LGMS records the session, track and mix hashes when queueing. Keep the source folder in place until the worker finishes. Allow disk space for the editable copy, an input backup and the production renders.
2. Before mastering, LGMS copies the session into **Editable/** and checks that its track settings reproduce the input mix. Changed media or a failed replay stops the job. A verified mastering checkpoint retains this editable copy for delivery recovery.
3. Open **Report.html** in the new production folder under the audio root. The **Editable stem mix** section links the session and individual WAVs. The editable controls reproduce the pre-master input. The retained audio may include additional mastering.
4. Save the manifest hash from `review_result` separately. After moving the complete delivery within the audio root, use `verify_delivery` to check the files and replay the editable copy independently. The receipt lists `stems`, `stem_session`, `stem_session_sha256` and `stem_replay_error` in full-scale units. Use the copied session with `mix_stems` for the next revision.

This path produces an LGMS session. Any original GarageBand package remains separate.

## Automatic balance from one submission

> Produce my saved LGMS session. Track 2 carries the lead and track 1 is the backing. Use auto_balance=[2,1] to try one targeted backing edit on a copy. Give me the retained audio and matched previews when ready.

Pass `auto_balance=[2,1]` to `enqueue_production` with a **MixSession.json** source. For multiple backings, use a list such as `[2,1,3,4]`. The first track is the lead. Every remaining track is a backing you authorise LGMS to adjust. Use distinct one-based numbers. Omit this option for a single production without automatic balancing.

With the [local worker](#unattended-local-audio-reviews) watching, one submission starts the baseline and allows at most one trial per listed backing. LGMS ranks eligible backings by summing the proposed cut in dB times the duration in seconds for each section. Ties follow your list order. This score estimates how much adjustment is proposed. It cannot establish musical quality. See **Backing priority** in the revision report when multiple tracks were assessed.

The worker checks the remaining tracks against the retained balance after each trial. A technical hold restores the prior balance for the next edit. The worker stops after two consecutive holds, when no eligible edits remain or when the list is exhausted. Keep the original session and any reference available. Each revision uses the preferences frozen at submission and needs space for a separate editable delivery.

1. Check `review_status(job=JOB_ID)`. A completed baseline can still have `auto_balance.state` set to `pending`. The next worker cycle checks the tracks. In manual `--once` mode each cycle needs a separate invocation.
2. Follow `auto_balance.chain` for the ordered job IDs. Check `review_status` on `auto_balance.latest_job` for the current step. The original job’s `child` and `child_state` describe the first revision only.
3. On a completed job with a skipped handoff, read `reason`. A failed handoff requires inspection. One retry is available if the worker is interrupted during handoff. Temporary folders from interrupted work are preserved.
4. Once the latest job is complete with no further pending handoff, check `review_result` on that job. Use the retained file and audition the matched previews. Open `delivery.stem_session` for the controls behind the retained audio. For older deliveries without `trial_stem_session`, follow `stem_revision.base_job` after a hold. No vote or release approval is inferred.
5. Pause, resume or cancel a pending handoff with `control_review` on the job that owns it. Once submitted, control the new child directly. An emergency stop pauses pending handoffs. Resetting the stop leaves them paused until resumed.

This option works on editable LGMS stem sessions. It cannot identify musical roles or operate GarageBand tracks directly.

## Learn from personal balance comparisons

> Show my balance preferences for the saved style. Use them for this new session with track 2 as lead and tracks 1 and 3 as backing. Keep the normal technical checks and give me matched previews.

1. Set the style before submitting a production. After a section automation revision, use `stem_revision_comparison` on its job ID and play the anonymous local previews. Use `blind_choice` only for the listener’s actual answer.
2. Call `balance_preferences` to inspect the counts and proposed maximum cut for the saved style. Pass `style` to check a different one. LGMS verifies the revision, reconstructs the anonymous previews locally and checks the decision again. Missing files and changed evidence can prevent verification. Keep earlier jobs and source files available. Replaying a long history can take time.
3. To use this information, pass `learn_balance=true` with `auto_balance=[2,1,3]` to `enqueue_production`. LGMS excludes trials sharing a stem file hash with this new session and freezes the resulting setting for all its automatic revisions. Omit `learn_balance` for standard processing.

LGMS counts up to 12 recent, technically passing standard section trials per style, using each stem file hash at most once. Ties and neither count towards the total. Unanswered trials, full-track trims, held revisions and reduced-cap trials do not count. Three or more preferences for the earlier mix representing at least 75% of the eligible trials lower the maximum cut from 2.5 dB to 1.25 dB. Other results leave it at 2.5 dB. A cap limits a proposed cut and never forces one.

These thresholds are conservative defaults for personal use. The comparisons include the full production, so they cannot isolate what caused a preference. They are separate from the independent listener acceptance benchmark.

## Check a lead against a backing track

For a completed editable production, try “Check lead track 2 against backing track 1 in job JOB_ID and show me where they compete.” Call `stem_balance_review(job=JOB_ID, lead_track=2, backing_track=1)`. Choose roles explicitly using one-based session order. The default review makes no edits.

LGMS applies the saved gain, automation and balance to each source. It compares the lead’s strongest 1–4.5 kHz band on the same side in quarter-second windows. The lead must exceed −52 dBFS and the backing must exceed it by at least 3 dB. Only runs of two or more windows count. A full-track proposal requires at least four qualifying windows covering 60% of the track. The first twelve intervals are reported in seconds.

**For occasional clashes** use `stem_balance_review(job=JOB_ID, lead_track=2, backing_track=1, section_automation=true)`. Each run of at least two windows qualifies independently. Read `sections` for the start, end and proposed cut in dB. Add `enqueue=true` to try it on a copy.

LGMS adds a volume dip of up to 2.5 dB with 50 ms ramps inside each section. It combines the dip with the original automation on the sample grid. The whole proposal is skipped if the result exceeds 512 points or goes below −90 dB. Each targeted section must show a smaller median presence-band gap on replay before the job is queued. The level change affects all frequencies in the backing during those sections. Later headroom adjustment and mastering can affect the whole mix.

**For sustained clashes** leave `section_automation` off. With `enqueue=true`, a justified trial lowers the **entire** backing track by up to 2.5 dB on a copy, including quieter sections. It remeasures competition before queueing the revision. The evidence describes the controlled stems before mastering. It cannot establish intelligibility or listener preference. Inspect `stem_revision.balance_review`, check the retained version and audition the matched comparison below. The same pair is skipped on the immediate child to avoid stacking automatic cuts.

## Compare a stem revision

> From my completed job, lower track 2 by 0.5 dB. Keep the previous mix if the new balance fails technical checks. Give me a blind comparison before showing the report.

Use `enqueue_stem_revision` with a completed production job ID and [stem edits](#edit-a-local-stem-mix). For example, use `edits=[{"track":2,"gain_db":-0.5}]`. Values are absolute settings. Only give this command for a job with a verified editable session. Preserve the channel count. Keep the local worker running and the parent folders available.

1. LGMS renders an independent copy with the requested controls and queues its production using the previous loudness target and reference, if present. The worker saves **Revision/Parent.wav** before mastering and includes that copy in its delivery checkpoint.
2. Check the new job with `review_status`. When complete, call `stem_revision_comparison` with the new job ID. Open the returned **Listen.html** locally. Use `blind_choice` only for a real listener’s response. The vote never overrides a technical hold.
3. Open **Previous mix and stem revision** in **Report.html** for the labelled comparison. **Revision/A.wav** is the prior retained audio and **Revision/B.wav** is the proposed version. The previews are matched within 0.2 LU. Technical checks include silent channels, local level changes, polarity, mono compatibility and loudness range.
4. Read `review_result.delivery.retained` for the selected audio. A hold keeps the previous mix. The **Editable** folder still documents the attempted change. To try another edit, pass the latest job ID to `enqueue_stem_revision`. After a hold, LGMS reuses the previous controls saved with this revision. Rejected controls do not carry forward.

### Check brief dropouts and mono cancellation

Open **Report.html** and listen to each flagged range in the two matched previews. Times mark the measured windows. A deliberate mute or change in stereo width can trigger a hold. Check the musical context before deciding which version you prefer.

LGMS compares the active channels over one second and scans overlapping windows of approximately 20 ms every 10 ms, including across one-second boundaries. It merges adjacent flagged windows. The change shown in dB is the largest loss in the flagged interval.

| Finding | What triggers it | What to listen for |
| --- | --- | --- |
| Brief channel dropout | The original channel exceeds −45 dBFS RMS and the revised channel falls below −70 dBFS RMS after overall gain compensation. | A word, attack or sustained note suddenly disappears on one side. |
| Brief mono cancellation | Both stereo levels exceed −48 dBFS RMS after compensation. Averaging left and right loses less than 6 dB in the original and more than 18 dB in the revision. | A sound is present in stereo but disappears when folded to mono. |

These checks run during mastering, whole-mix comparisons and comparisons against both the previous and starting mixes where available. A flagged proposal stays available for listening while LGMS keeps the fallback. Each comparison stores up to 100 events. The short-window entries include start and end frames, with the end frame excluded. A gap shorter than one window can escape detection. The checks measure changes relative to a baseline and cannot establish that the source is free of defects.

### Hear flagged changes

Open **Report.html → Hear flagged changes**. Each card gives the time in the full track and the time to listen for in the excerpt. The player labels tell you which two versions you are hearing. The numbered files in **Listen/** work offline if your browser cannot play 24-bit WAVs.

LGMS selects up to three technical findings per production, prioritising short-window findings and covering different comparisons before repeating a pair. Each excerpt lasts up to five seconds, normally starting two seconds before the finding. If a repeat adjustment is available, two additional pairs begin at the first occurrence and its return. Compare A at both positions, then B at both positions. If no comparison has an eligible timestamp, the section is omitted.

- **A and B** contain the exact samples from the corresponding full previews, which were matched within 0.2 LU. A short passage may differ in loudness. Keeping its original gain makes a sudden drop audible.
- **MonoA and MonoB** appear for stereo cancellation findings. Each file averages left and right without a gain boost. Compare these with the stereo excerpts at the same playback volume.
- A rejected proposal can differ from the retained mix. When that happens LGMS skips excerpts from the starting-versus-retained pair for findings about the proposal. The previous-versus-proposed previews remain available.

These are labelled listening aids. Use a separate randomised comparison to record a preference. `verify_delivery` rebuilds the expected excerpts from the saved previews in memory, checks their hashes and returns `listening_cues` when present. Keep the entire **Listen/** folder with the delivery.

### Hear the whole revision chain

> Compare the starting mix with the retained version from my last stem revision. Give me a blind player before showing me which version is which.

Run `stem_revision_comparison(job=LATEST_JOB_ID, whole_chain=true)` with a completed stem revision. On an automatic run, find the latest ID under `review_status.auto_balance.latest_job`. LGMS compares the chain’s initial retained render with the latest retained audio. If both are identical there is no new pair. Whole-chain votes stay separate from individual stem preferences.

After the first accepted change, each new stem revision is checked against both the previous retained mix and the starting mix. Either check can trigger a hold. This catches gradual level, phase or dynamics problems that individual steps can miss. If both baselines are identical, LGMS only needs the previous-mix check.

| File in Revision | What it contains |
| --- | --- |
| `A.wav` and `B.wav` | Previous mix and proposed revision |
| `Baseline.wav` | Starting mix when different from the previous mix |
| `ChainA.wav` and `ChainB.wav` | Starting mix and retained version, matched within 0.2 LU when a second check runs |

The cumulative measurements in `revision_check.chain_comparison` assess the **proposal**. Its preview B plays the **retained** version, including after rollback. Keep the full delivery together for verification. When continuing an older revision without chain metadata, the earliest available baseline is its saved parent.

### Reopen or roll back an editable revision

New stem revisions include two independently verified sessions. Budget local space for both sets of stems and their rendered inputs, plus the mastering outputs. Keep the parent folder available until the worker has backed it up. After delivery, the revision folder can be moved as a unit within the authorised audio root.

| Receipt field | What to open |
| --- | --- |
| `stem_session` | Controls for the retained balance, including after a technical hold |
| `previous_stem_session` | Earlier balance in `Revision/Editable/MixSession.json` |
| `trial_stem_session` | Attempted change in `Editable/MixSession.json` |
| `premaster` | Unmastered audio corresponding to the retained stem balance |
| `premaster_sha256` | Checksum of the WAV named by `premaster` |
| `previous_premaster` | Verified earlier input to mastering in `Revision/ParentPremaster.wav` |
| `trial_premaster` | Input to the attempted mastering pass in `Review/Premaster.wav` |

Use `verify_delivery` with the original manifest hash. It checks both sets of files, replays each session and checks the recorded edits against the two sets of controls. The session paths are relative to the delivery folder. To start again from the earlier controls, use `enqueue_production` with the previous session path and `expected_session_sha256` set to `previous_stem_session_sha256`. This creates a new production. For exact previous mastered audio, use `Revision/Parent.wav`. Editable sessions reproduce the pre-mastering input. Earlier deliveries without `previous_premaster` still point to the attempted premaster. Keep the earlier job available for those revisions.

### When a vocal production keeps the dry balance

If LGMS retains `OriginalComparison/Dry.wav`, that file is already unmastered. New deliveries point `premaster` to it and `stem_session` to `OriginalComparison/Editable/MixSession.json`. This session contains copies of the original backing and lead at their relative levels, with shared trim only when needed for headroom. Verification compares the rebuilt sum with the dry WAV to within 0.0000004 of full scale, allowing for float and 24-bit rounding.

The processed controls remain in the top-level `MixSession.json`. Use `processed_stem_session` and `trial_premaster` to inspect that attempt. Older dry deliveries and retained vocal revisions without a corresponding saved balance cannot start a verified stem revision directly. Keep their originals and use a new production from the verified input copies.

**If a request times out**, repeat the same call with the same parent ID. For requests submitted since this update, `enqueue_stem_revision` and `stem_balance_review(enqueue=true)` reuse the saved job and return `existing=true` when the edits, review evidence and preferences match. Keep the order of edits and numeric values unchanged. A paused job stays paused. Check `review_status` before resuming. Cancelled, failed or interrupted jobs stay stopped unless you deliberately submit the same request with `retry_terminal=true`. That starts a new copy. A crash before the queue transaction commits can leave an unqueued folder. LGMS preserves it.

Two consecutive holds stop that chain. An accepted technical revision resets the count. A pass establishes technical eligibility only. Musical preference and release approval still require human judgement. This command processes local WAV sessions and never changes GarageBand controls.

## Evidence for real listening and project sessions

Use acceptance_status for the local counts. It re-reads files and may take time on a large set. The ledger is empty until the owner explicitly registers eligible sessions in Terminal. The agent cannot register a session through the studio MCP. Use a predeclared cohort and log failed attempts separately. Never enrol synthetic, simulated or repeated material.

1. On the Mac, use the verified-copy workflow. Export an aligned baseline inside the session. Make a real change on the copy, save, close, reopen and export through the studio. The action log must show the ordered open, save, close, reopen and export sequence without unresolved calls. Confirm the actual musical changes and original integrity.
2. Use the completed job from `project_mix_pass` or `project_arrangement_pass`. For a manual edit, run `enqueue_production` on the updated session WAV. Keep the pre-edit bounce in the session outside the production output.
3. Before inviting an independent listener, run `acceptance_preflight` with the saved `working` path and completed `job`. It defaults to `Baseline.wav` beside `Edit.band`. For a manual edit, supply `baseline` if the filename differs.
4. Check `cohort_blockers`. A repeated project, previously registered audio or a full cohort rules out a new entry. For a linked job run `mixer_comparison` with the same job. For a manual edit, confirm the baseline really came from the original before using `blind_compare` with that file first and the retained candidate second. Share only the local blind player with the listener. Record the actual answer using `blind_choice`. Ties and neither count as non-wins.
5. Only the owner should run this command, replacing the example values. Use an anonymous listener code. Count routine prompts during the production run, excluding the initial instruction and collecting the later listening vote.

```bash
.venv/bin/python acceptance.py --working "$WORKING" --job "$JOB" --trial "$TRIAL" \
  --listener "$LISTENER_CODE" --prompts "$PROMPT_COUNT" --device "$PLAYBACK_DEVICE" \
  --attest-real-independent-listening
```

The preflight checks the original and backup, saved change, action sequence, technical pass and retained candidate. It measures `measured_gap_lu` on temporary previews and removes them without creating a trial. No slot is reserved. The final registration rechecks the evidence. Legacy entries without decoded audio fingerprints can still collide during revalidation. The tool cannot establish that a real person listened, verify the origin of a manual baseline or certify live Mac operation.

Use the same anonymous code for the same person. LGMS rejects duplicate codes after Unicode compatibility normalisation, case folding, removal of format characters and whitespace cleanup. When older codes collide, both entries are withheld from the totals and appear under `repeated_listener_sessions`. Distinct codes cannot prove independent listeners. Only register genuine independent comparisons.

Only a retained Candidate.wav with a passing technical review can count as the second source. Registration and each status check repeat the local comparison. Budget time and temporary disk space for FFmpeg. A missing decoder, changed file or different rendering result after a toolchain update can leave a session unverified. Preserve the original evidence and recheck with the original toolchain. Never replace a listener’s answer to resolve an error.

Read `missing` as unused cohort slots. `valid_sessions_needed` also includes enrolled sessions that failed revalidation. `candidate_preferences_needed` measures the shortfall against 90 wins. `prompted_sessions` counts verified sessions requiring intervention. A full cohort can still fall short of any of these targets.

LGMS fingerprints both exports after local decoding to 24-bit PCM, before loudness matching. Reusing either recording across sessions is rejected even when the file header or A/B order changes. This detects exact decoded repeats only. Trimming, resampling or changing gain can produce distinct fingerprints for the same performance. New registrations also pin a digest of the recorded ballot and trial evidence. An altered decision or replay no longer counts.

Use `unverified_by_stage` to locate problems without exposing listener codes. Check owner details for `registration`, the project and local audio toolchain for `session_or_replay`, and preserved records for `changed_session` or `changed_ballot_or_audio`. If older records share an export, `repeated_audio_sessions` counts all affected revalidated sessions and excludes them from totals. `legacy_unpinned_sessions` counts otherwise valid older registrations that lack the new ballot digest. Their comparisons are still replayed. Keep the original records intact.

Each registration requires a distinct original path, original package hash, editing session, selected output digest, trial and listener code. Revalidation removes invalid evidence from the live counts without deleting its record. The numeric checks do not independently establish listener identity, blind conditions, project provenance, artistic merit, a complete failure denominator or the absence of all corruption. Monitor these separately. This ledger does not grant release approval.

## Edit a local stem mix

> Open the MixSession.json from my last vocal production. Verify it against its saved session hash. Bring track 2 down 1.5 dB, then raise it by 1 dB from 40 to 42 seconds and hold there. Render a new version and verify the result. Keep the previous mix.

New vocal production folders include **MixSession.json**. Track 1 is the processed backing and track 2 is the processed lead. At unity they reconstruct **VocalMix.wav** before mastering. Check the retained path in the delivery receipt separately. A production can retain an earlier mix after a failed check.

To start from your own stems, call `mix_stems` with up to 16 local files in track order. Export from the same timeline origin. Matching frame counts cannot establish musical alignment. Use distinct mono or stereo integer WAVs with identical rates and lengths, 16–192 kHz, at least one second and at most 32 million channel samples per file and output.

```json
{
  "sources": ["Drums.wav", "Bass.wav", "Keys.wav", "Lead.wav"],
  "edits": [
    {"track": 3, "balance": -0.25, "gain_db": -2},
    {"track": 4, "gain_db": -1.5, "automation": [[0, 0], [40, 0], [42, 1]]}
  ]
}
```

To revise an existing session, replace `sources` with `session` set to the path of MixSession.json. Pass the original `session_sha256` as `expected_sha256` when available. For production deliveries this value is called `stem_session_sha256`. Omitted controls carry over. Each track can appear once per call.

| Control | Behaviour |
| --- | --- |
| `gain_db` | Fixed gain from −90 to +12 dB. |
| `balance` | From −1 (left) to +1 (right). Centre leaves both channels at unity. Movement attenuates the opposite channel. Mono is duplicated for stereo output. |
| `mute` | Silence this track while preserving its settings. |
| `automation` | Up to 512 increasing [seconds, additional dB] points. Gain interpolates linearly in dB and holds the first and last values beyond the endpoints. An empty list clears the curve. |

Each call creates a private **LGMS-Mix-** folder under the audio root with checked stem copies, a 32-bit PCM **Mix.wav** and a new **MixSession.json**. The mixer attenuates the summed channels together when the sample peak exceeds 0.98 full scale. This leaves true-peak measurement and mastering to a separate production pass.

Keep the entire folder together. Call `verify_stem_session` with the session path and optional saved hash to check the media and replay the settings in memory. New stem mixes require exact sample equality. Processed production stems allow an absolute error of 0.0000002 full scale for rounding. The JSON session controls rendered stems. Original GarageBand regions, instruments and plug-in settings remain in the separate project.

## Print stems for another DAW

> Export the retained session from my completed production with export_session_stems. Use the saved manifest hash. Tell me where to find the WAVs, the gain to apply to the group and how closely the sum matches.

Pass the production folder as `session` and its saved `manifest_sha256` as `expected_sha256`. LGMS verifies the delivery and selects the retained session, including the earlier balance after a rejected edit. For a standalone session or a specific alternative, pass its **MixSession.json** path and `session_sha256` instead. A stereo-only delivery has no editable tracks to print.

The tool creates a separate **LGMS-Stems-** folder under the audio root. Each numbered WAV starts at frame zero and includes the session gain, balance, automation and common trim. A muted track prints silence. Keep the original editable session for later changes. Allow about 17.3 MB per minute per stereo track at 48 kHz, plus 23 MB per minute for the 32-bit stereo reference.

1. Import only the numbered **Track-** WAVs at the same start time and sample rate. Keep **Reference/Session.wav** out of the group to avoid doubling the mix. Leave channel levels at unity and disable normalisation, pan compensation, effects and time stretching.
2. Route the tracks to a single group. If individual peaks needed extra headroom, apply `restore_bus_gain_db` once on the group. Use a floating-point mix bus.
3. Compare with the saved session mix before mastering. The check covers the saved mixer controls. Master limiting and other later processing are separate.

**Stems.json** records the file hashes, muted tracks, gain correction, maximum absolute sample difference and tolerance in full-scale units. LGMS reads back every printed track and compares the sum with the session mix, allowing for rounding and measured session replay error. A folder without the final manifest is incomplete. Keep the returned manifest hash separately. This check does not test playback in another DAW or approve a release.

## Verify an archived stem export

> Use verify_exported_stems on my archived LGMS-Stems folder. Compare the manifest with the hash I kept separately. Tell me whether the tracks still sum to the session mix and report the maximum sample error.

Keep the complete folder under your configured audio root. Pass its path as `folder` and the **Stems.json** hash returned by `export_session_stems` as `expected_sha256`. This is a different hash from the one used to verify the production folder. Without a saved hash, `external_hash_checked` is false and the check establishes internal consistency only.

- **New exports** include **Reference/Session.wav**, the session mix before mastering. LGMS verifies the numbered files, their alignment and muted tracks, restores the group gain in memory and compares the sum with this reference. Look for `sum_checked` set to true.
- **Older exports** lack the reference. LGMS checks file integrity and audio layout. It returns `sum_checked` set to false and no measured error.
- Keep unrelated WAVs outside the export folder. Missing, linked, changed or additional track files fail verification. The check leaves the folder unchanged.

## Stem delivery and dynamic EQ

For an instrumental backing and a separate aligned vocal, both production_pass and enqueue_production now produce Lead.wav and Backing.wav alongside VocalMix.wav. They are processed, bus-trimmed, 32-bit integer PCM stems. Sum them at unity with no additional panning or effects to reconstruct VocalMix.wav. The workflow reads them back and checks maximum absolute reconstruction error against 0.0000002 on a full-scale range of ±1. This is before loudness mastering. A stereo mix alone does not yield these stems.

The vocal path detects bursts of high-frequency energy relative to the 1–4 kHz band on the isolated vocal. Reduction is limited to 3 dB in the 5–10.5 kHz band, with the upper edge capped at 46% of sample rate. It bypasses de-essing when reduction above 0.5 dB would occupy over 35% of the file or last over 800 ms continuously. These are conservative heuristics. Check breath sounds and consonants by ear. Production.json contains the proposed and applied peak reductions, activity times and stem_sum_max_error. After updating an existing worker, restart it to load the new checks.

For new adaptive vocal jobs, the normal −30 dBFS threshold can fall to −48 dBFS within 120 ms of a qualifying vocal window. The lower threshold also applies when body energy exceeds that threshold minus 4 dB. Calibration requires at least 100 ms of 150 Hz–4 kHz activity above −60 dBFS and 6 dB above the high band. The threshold follows the 75th percentile of those windows minus 8 dB. The vocal gain stays unchanged outside the filter. Older queued policies retain their fixed threshold.

In Report.html, compare the peak control setting with the measured trial. LGMS measures the filtered signal again in 5 ms windows where the proposed cut exceeds 0.5 dB. It restores the untreated vocal if high-band reduction is under 0.2 dB, there are no qualifying windows for a proposed cut, or measured body level changes by more than 0.5 dB. A missing body measurement means the signal was too faint. The `deess` result describes this stage of the proposed mix. Check the retained file before assuming the processed mix won.

For direct control, call dynamic_eq on an integer mono or stereo WAV under the audio root. Use a fresh WAV output. This example attenuates only when the selected bands exceed their thresholds.

```json
{
  "source": "Mix.wav",
  "destination": "Mix-EQ.wav",
  "attack_ms": 8,
  "release_ms": 100,
  "bands": [
    {"low_hz": 180, "high_hz": 340, "threshold_db": -24, "ratio": 2, "max_cut_db": 2},
    {"low_hz": 5100, "high_hz": 9000, "threshold_db": -28, "ratio": 2.5, "max_cut_db": 3}
  ]
}
```

Allow 1–5 ascending non-overlapping bands below half the sample rate. The detector uses linked stereo power in five-millisecond blocks, with separate gain envelopes per band. Filtering is offline and zero-phase. Listen for ringing around transients. The output is a separate 32-bit PCM WAV with a sample peak guard at 0.98. This does not verify inter-sample peaks. Run a release check on the final master. The tool reports per-band activity, gain reduction, any global trim and the output digest.

## Hear the full vocal processing chain

For a separate backing and vocal, start with OriginalComparison/A.wav and B.wav. A is a reconstruction made by adding the raw stems at unity with a common trim if necessary. The sum cannot reproduce unprovided GarageBand faders, panning or effects. B uses the selected render. Both previews are measured again after attenuation and must match within 0.2 LU. These labels are fixed. For a randomised trial, use blind_compare on Dry.wav and the selected render.

Production.json records whole_mix measurements, review reasons and up to 100 timestamped events. For an initial vocal job, when whole_mix flags a problem, retained points to Dry.wav for comparison and the overall status cannot pass. The selected path still identifies the mastering choice for audition. Review/A.wav and Review/B.wav in a queued job cover only the mastering stage. Earlier jobs lack the new full-chain check. Submit a new job to evaluate them.


## Include a harmony in a production pass

> Queue a production with Backing.wav and the isolated Lead.wav. Add a lower harmony in F minor at 94 BPM. Keep the lead and backing intact, deliver the editable MIDI and let me compare the extra part blind.

Both `enqueue_production` and `production_pass` accept these arguments. Substitute the song’s confirmed key and fixed tempo.

```json
{
  "source": "Backing.wav",
  "vocal": "Lead.wav",
  "harmony": {"key": "F minor", "bpm": 94, "direction": "below"}
}
```

Omit `harmony` to leave the workflow unchanged. The job stores the request with the production instructions. If delivery resumes from a verified master, LGMS can recreate the requested preview without mastering again. The optional part always uses verified copies of the original lead and backing. It stays out of the retained mix, including when a listener likes the idea.

- For a blind trial on a completed queue job, call `vocal_edit_comparison` with the job ID and `edit="harmony"` **before** opening the labelled report. Open the local player and use `blind_choice` only for an actual listener response. This comparison covers the raw stem balance with and without the synthetic guide. It cannot be promoted through `enqueue_vocal_choice`.
- For labelled playback, open **Optional vocal harmony** in **Report.html**. The **Harmony** subfolder holds MIDI, a note timeline, the guide, both mixes and two previews matched within 0.2 LU. All seven are covered by [delivery verification](#verify-an-audio-delivery).
- If the tool cannot find suitable notes or verify matched levels, the report explains the skip. The main mix can still be delivered. Use the separate [harmony tool](#audition-a-vocal-harmony) to try a different key or direction without rerunning production.

## Audition a vocal harmony

> Use vocal_harmony_preview with source Lead.wav, backing Backing.wav, key F minor, bpm 94 and direction above. Show me the matched previews, the editable part and any notes you skipped. Leave the project untouched.

Use your actual fixed tempo (20–300 BPM) and major or natural minor key. Choose `above` or `below` (default). Supply an isolated monophonic lead. The optional backing must start at the same point and share the lead’s frame count and rate. Use local mono or stereo integer PCM WAVs of at least one second, 16–192 kHz, up to 32 million channel samples each.

LGMS follows the stronger lead channel, keeps stable in-key notes within 38 cents of equal temperament lasting 0.2–20 seconds and proposes a diatonic third in MIDI range 40–84. When the backing yields a sustained triad estimate, LGMS omits proposed pitches outside the triad for overlaps of at least 100 ms. Unrecognised chords receive no such check. Short runs, expressive slides and tuning changes can confuse the detector. If no notes survive, the tool returns `skipped` without writing an output folder.

A successful preview creates a private **LGMS-Harmony-** folder beside the lead.

- Play **A.wav** for the original balance and **B.wav** for the same sources plus the guide. The previews are matched within 0.2 LU. The backing and lead are summed at unity before a common safety trim when both are present.
- **Guide.wav** is the synthetic “ah” part alone. **Layered.wav** includes it with the supplied audio. **Balance.wav** is the baseline sum when using a backing. The guide has no lyrics and does not copy the singer’s voice.
- Use **Harmony.mid** as an editable starting point at the same project tempo and timeline origin. **Harmony.json** records the note times, pitch estimates, rejected proposals, gain and hashes. **Inputs** holds verified copies of the supplied WAVs.

This tool leaves the project unchanged. Audition the part against the song before using it. Live GarageBand import and real vocal quality remain unverified.

## Review a vocal take

> Call `vocal_review` on Lead.wav with Guide.wav as the guide. Show me the three largest sustained pitch differences and any early or late entries. Leave both recordings unchanged.

Use an isolated, predominantly single-voice PCM WAV. The optional guide should be an authorised performance of the same part with the same sample rate, start point and frame count. For a read-only review without a guide, omit it and optionally set `a4_hz` from 400 to 480 Hz. The default is 440 Hz. No audio is written by this tool.

For a full production, supply `source` (instrumental), `vocal` (isolated lead) and optionally `guide` to `production_pass` or `enqueue_production`. A separate `reference` can be a finished mix of a different length. LGMS backs up the guide and reference and excludes both from the mix. The report and `diagnosis.vocal_review` show measurements on the original vocal. Without a guide, the production workflow compares to equal temperament at A4 = 440 Hz. `diagnose_audio` also includes this default check when given a separate vocal.

| Reading | What it means |
| --- | --- |
| Pitch offset | Positive means higher. A semitone is 100 cents. Offsets of at least 25 cents are listed against the nearest equal-tempered pitch or the simultaneous stable guide pitch. A large difference can be another note or register. |
| Entry offset | Positive means the lead starts later. The tool checks for sustained periodic sound, so a breath or consonant may begin earlier. Only unique matches within 240 ms are paired. Offsets of at least 60 ms are listed. An entry already in progress at the first analysis window is excluded from pairing. |
| Periodicity | A repeating waveform gives a higher value. This statistic cannot establish the intended pitch or artistic quality. |

LGMS checks the stronger channel in 80 ms windows every 20 ms. It estimates fundamentals in the 65–900 Hz range and requires at least 18 consecutive qualifying frames for a sustained pitch. It skips spans with a central 80% pitch range over 30 cents. The first 40 flagged spans and first 40 entry differences are shown with total counts. Strong vibrato, slides, layered voices, bleed and octave errors can create missing or misleading readings. A clear list can mean insufficient stable material. Check flagged passages by ear. The tool applies no automatic pitch or timing correction.

## Audition a pitch alternative

> Run `pitch_preview` with Lead.wav as the source and Guide.wav as the guide. Keep my original performance intact and give me the matched comparison and timing of each edit.

Supply two isolated, single-voice WAVs of the same part with matching start, duration and sample rate. Use an authorised guide that represents the intended pitch. The guide supplies measurements only. LGMS creates a private folder containing verified input copies, a decision log in **Pitch.json** and, when the checks pass, these files.

| File | Purpose |
| --- | --- |
| Pitch/A.wav | Original vocal preview |
| Pitch/B.wav | Adjusted vocal preview matched within 0.2 LU |
| Pitch/Alternative.wav | Full-length isolated 32-bit PCM vocal with the accepted local edits |

For a new `production_pass` or `enqueue_production` with a guide and adaptive vocal treatment, the same check runs automatically. Use **Optional pitch alternative** in Report.html or read `pitch_preview` from the result. The decision log is part of Production.json. Dry jobs skip this step. The lead in the main mix keeps its original tuning. To audition the alternative in context, use it as the isolated vocal in a fresh pass with the same backing. Keep the original pass for comparison.

The processor considers up to 40 reported offsets and attempts only stable passages 25–60 cents from the guide. It reserves 80 ms at either end, then requires 0.6–12 seconds and at most 800,000 frames inside those margins. It blends nearby periods of the source vocal with smooth transitions and a shared stereo timing map. A proposed edit must move the centre at least 8 cents closer, leave at most 24 cents of error and avoid crossing the guide. Two consecutive failed attempts stop exploration. LGMS rejects excessive level changes and requires the alternative to measure at or below −1 dBTP and within 0.5 LU of the source before matching previews.

If `status` is `unchanged`, read `reason` and `decisions`. No alternative passed all checks. A sustained difference can be intentional. Check timbre, articulation and the edges of edited passages by ear. The tests use synthetic tones. This tool does not correct timing, evaluate lyrics or establish that a real performance sounds better. Keep the whole folder local.

## Audition a timing alternative

> Run `timing_preview` on Lead.wav with Guide.wav as the guide. Preserve the originals. Show me which phrases moved, how far they moved and where I can hear both versions.

For an isolated lead and a guide performance of the same part, use WAVs with a common start, frame count and sample rate. Use a vocal guide rather than the backing track. The tool checks the original timing before writing a separate full-length alternative. It never inserts audio from the guide.

- **Timing/A.wav** and **Timing/B.wav** are the original and adjusted vocal previews, matched within 0.2 LU. Compare at a fixed playback volume.
- **Timing/Alternative.wav** is the 32-bit PCM vocal stem to try against the backing. It keeps the original frame count. The pitch alternative, if present, is a separate edit of the same original.
- **Timing.json** records the decision for a standalone run. A production run includes `timing_preview` in Production.json and links the files from Report.html. If the status is `unchanged`, check `reason` and `decisions`. Only use completed outputs.

New `production_pass` and `enqueue_production` jobs try this automatically when supplied with a guide and an adaptive lead. Dry jobs and older queued jobs skip it. The main mix always keeps the lead's original timing. To test a new mix, use the alternative as the vocal in a fresh job. Keep the original mix for comparison.

The processor checks up to 40 flagged entrances and considers offsets of 60–160 ms. It groups audio activity separated by less than about 250 ms, then checks for a single sustained entry per phrase, comparable durations and silent boundaries. Phrases must last 0.3–12 seconds. Moves are 40–100 ms toward the guide and must leave at least 80 ms of digital silence around the moved region. Room tone and bleed can prevent safe movement.

The processor copies all channels together without time stretching. It verifies the moved samples, checks the full sequence of detected entrances and reads back the exported PCM. Failed remeasurement discards the proposed changes. The output must pass peak and loudness checks before delivery. The detector follows periodic sound, so a breath or consonant can precede its estimated entrance. Listen against the backing to judge phrasing. These checks have been tested on synthetic signals only.

## Hear a vocal edit with the backing

Supply a backing, an isolated lead and a time-aligned guide to a new adaptive production job. Each eligible edit gets its own comparison. Pitch and timing changes are auditioned separately. The main mix stays unchanged.

For a blind listen, use the job ID from `enqueue_production` once the job completes. Open the returned Listen.html before checking the labelled report.

> Run `vocal_edit_comparison` for my completed job with edit set to pitch. Give me the player without revealing the order. Wait for my choice.

Repeat with `timing` if available. Only use `blind_choice` after listening. A vote records a preference for the pair. It does not apply the edit or train the vocal effects chain.

For a labelled listen, open Report.html. Under Pitch or Timing, **Context/A.wav** uses the original lead and **Context/B.wav** uses the alternative. Both use the raw backing at the same relative gain, with peak protection and measured loudness matching within 0.2 LU. Neither contains the guide, reference, mastering or effects from the processed mix. If the sum cancels, the levels cannot be verified or free space is insufficient, check the reason in the report. Standalone previews and older jobs only provide the isolated comparison.

## Mix the take you chose

After a new `vocal_edit_comparison` trial, record the listener's actual answer with `blind_choice`. The result reveals `vocal_choice`. If the alternative won, you can request the following in the same conversation.

> Queue the take I chose with `enqueue_vocal_choice` using that trial ID. Keep my previous mix. When the new job completes, check both technical reports and start a blind `vocal_revision_comparison` with the new job ID.

The first command rebuilds the blind previews locally and checks the parent job and alternative stem. It confirms that the ballot is unchanged in the transaction that queues the revision. A changed decision stops submission. Pending trials, ties, neither, votes for the original and older trials without edit information cannot trigger a revision. Keep the original files and job folder in place. Use an authorised running worker to process the queue.

The new job takes a fresh backup, keeps the original backing, optional reference, loudness target and frozen vocal policy, and uses just the chosen alternative as the lead. It omits the guide to avoid producing another round of corrections. Repeating the command for the same trial returns the current or completed job. Report.html and `review_result` identify the parent job and trial.

### Check a revision against the previous mix

For a current guided production, the worker backs up the previous retained audio, editable session and premaster before processing the listener-selected lead. Allow room for both balances. The mastering checkpoint includes these copies for recovery after interruption.

| Local path | Contents |
| --- | --- |
| `Revision/Parent.wav` | Previous retained audio |
| `Revision/ParentPremaster.wav` | Unmastered input for that balance |
| `Revision/Editable/MixSession.json` | Previous controls and aligned stems |
| `MixSession.json` | Processed trial with the selected lead |
| `Review/Premaster.wav` | Unmastered processed trial |

Use `verify_delivery` with the original manifest hash after moving a delivery within the audio root. Open `delivery.stem_session` and `delivery.premaster` to follow the retained version. A held revision points to the previous files. Its alternative vocal remains available for review. Older parent jobs without an editable session support audio-only rollback. For older dry balances with no matching dry session, start a new production from verified inputs.

LGMS checks the revision against its own dry stems first. It then compares that result with Parent.wav. A failure or review flag at either stage keeps Parent.wav as the playback and reference source. No project or earlier render is overwritten.

Open **Report.html** for the decision and any flagged seconds. **Revision/A.wav** plays the previous mix and **Revision/B.wav** plays the revision, matched within 0.2 LU. The local version can be the revised dry sum when processing was rejected. In `review_result`, check `revision_check.keep_parent`, `reasons` and `local_mix`. The previous mix remains available for rollback even after a pass.

The checks cover the release limits, loss of more than 2 LU of loudness range, and changes in level and mono compatibility in one-second windows, plus [brief dropout and mono cancellation checks](#check-brief-dropouts-and-mono-cancellation) after accounting for overall gain. Pitch and timing edits can shift the waveform, so negative correlation between takes alone does not force rollback. These tests cannot establish that an edit sounds better.

The blind comparison uses the same two versions even after rollback. Older jobs without a revision check use the version retained by each job. After a real vote, `preferred_job` identifies the chosen job or remains empty for a tie or neither. A listening preference leaves all technical holds in place and never authorises release.

## Make room for the lead

> Run `production_pass` on Backing.wav with Lead.wav as the isolated vocal and `vocal_chain="adaptive"`. Show me the affected bands, the first three places to listen and the matched comparison.

New adaptive passes use the vocal to control EQ on the backing. The detector checks 1–1.5, 1.5–2.2, 2.2–3.2 and 3.2–4.5 kHz separately every 10 ms in approximately 40 ms windows. A band qualifies when the lead exceeds −52 dBFS, sits within 12 dB of the strongest vocal presence band and the backing exceeds it by at least 3 dB. The same gain applies to left and right. The cut is capped at 2.5 dB with 25 ms attack, 120 ms release and 100 Hz transitions. These are control settings. Actual changes depend on the signal.

Read **Vocal space** in Report.html for peak reductions and intervals above or equal to 0.5 dB. The `vocal.bands` field in the production result and queued `review_result` includes the first 20 intervals per band. Check consonants, snare attack and harmonics against the original balance. A lack of qualifying overlap leaves the backing EQ alone. The de-esser, shared gain trim and mastering can still affect the result. To skip vocal treatment, choose `dry`.

The worker keeps the previous broadband processor for jobs queued before this change. New adaptive and learned jobs use the selective processor. Earlier choices remain available with `vocal_preferences(processor="broadband")`. The default history and new learned decisions use only choices made on the selective processor. A blind comparison evaluates the combined vocal chain.

## Personal vocal trials

For a backing and isolated vocal, LGMS can use your previous choices to decide whether to apply its vocal processing. This compares the combined effect of de-essing and backing reduction. It cannot tell which individual effect you liked. The studio keeps your history locally for this audio root. Use a separate root for another listener.

1. Set an optional style with `save_preference` before queueing. Run `enqueue_production` with the instrumental as source, the aligned lead as vocal and `vocal_chain="adaptive"`. Check the completed job with `review_result`.
2. Call `vocal_comparison` with that job ID. It checks the production files and creates a randomised pair from the dry stem sum and the processed premaster. Both previews are measured within 0.2 LU. Failed productions, dry runs and untreated pairs are ineligible.
3. Open Listen.html locally. Use `blind_choice` once with the actual listener's A, B, tie or neither. Record your own preferences only. Never have the agent choose for you. The answer reveals the treatment. Ordinary `blind_compare` votes and unfinished trials are excluded from personalisation.
4. Read `vocal_preferences` for the saved style or specify a style. The newest 12 eligible decisions are considered, skipping repeated input file hashes and comparisons that reuse the same decoded audio on either side. Three wins and at least 75% of all counted decisions are needed for a recommendation. Ties and neither count toward the total. A recommendation is a heuristic for your taste. It cannot establish independent listener approval.
5. Choose a mode for `production_pass` or `enqueue_production`. A per-job instruction overrides a saved preference. Queue submissions freeze the decision and trial IDs. Later votes affect future work only.

| vocal_chain | Effect |
| --- | --- |
| `adaptive` | Default. Apply the bounded vocal treatment when justified by the signal. |
| `dry` | Skip de-essing and backing reduction. Preserve the balance with a common gain trim. Mastering and quality checks still run. |
| `learn` | Apply the recommendation for this style. Use adaptive when evidence is insufficient. |

To opt in across jobs, explicitly request `save_preference` with key `vocal_chain` and value `learn`. Clear that setting with an empty value to restore the default. Clearing the setting keeps the local decision history. No preference grants project access or release permission.

## Timestamped input diagnosis

Use `diagnose_audio` for a read-only pass on a local integer PCM WAV. Supply `source` for a stereo or mono mix. For two aligned stems, supply the instrumental as `source` and the isolated lead as `vocal`. The [production input limits](#one-pass-production-checks) apply. Check alignment yourself because equal length and sample rate cannot establish timing.

The same input analysis runs before vocal treatment and mastering in new production passes. Read `diagnosis` in the direct result, Production.json or a completed job's `review_result`. Older jobs have no diagnosis. The tool groups adjacent windows by issue, track and relevant channel or band, then returns up to 60 events in severity and time order. The total event count includes omitted events. Times are seconds from the start of the files. Evidence describes the strongest window in each event.

| Observation | How to interpret it |
| --- | --- |
| Near full scale | At least three samples in one channel reach 0.9999 of full scale within a quarter-second window. Examine the waveform before concluding it clipped. |
| Mono loss | Folding the stereo source to mono loses over 6 dB relative to channel RMS. Check for missing musical content on a mono speaker. |
| Stem cancellation | The combined level drops over 6 dB below the level expected from independent stem powers in one channel. Check timing and polarity. |
| Presence overlap | Backing power exceeds the lead by at least 3 dB in its strongest active sub-band between 1 and 4.5 kHz. Listen for obscured syllables. |
| Steady tone | A narrow 50 or 60 Hz peak exceeds nearby bins by 20 dB for at least three consecutive seconds. Check whether it belongs to the music. |

These are listening cues. Severity sets the review order and confidence is qualitative. A flagged frequency alone never triggers a notch, polarity flip or repair. A clear report cannot certify a recording as distortion-free or release-ready.

## Find transitions and quiet gaps

> Run `transition_map` on Mix.wav. Give me the three strongest transitions, what changed at each one and any internal gaps to check. Keep the original untouched.

Use a local PCM WAV at 16 kHz or above with at most 32 million channel samples. The tool only reads the file. Open **Report.html → Arrangement cues** after a new production, or check **diagnosis.transition_map** in `production_pass` and `review_result`. For a read-only diagnosis the map is under `diagnose_audio` → `transition_map`. With separate backing and vocal files, the map describes the backing before processing.

The graph shows half-second RMS levels. Gold lines mark up to three changes to hear first. Lavender spans show internal quiet gaps of at least one second. Leading and trailing quiet are excluded from the gap list. The quiet threshold is 40 dB below the 90th percentile of window levels, with a floor of −70 dBFS.

Each transition compares two seconds on each side of a half-second boundary. LGMS flags sustained level changes of at least 5 dB or shifts of at least 40% of the measured energy distribution across five frequency bands. It checks three neighbouring windows on each side and keeps strong cues at least two seconds apart. The report lists up to 60 transitions and 60 gaps. Timestamps are approximate.

Listen for a lost entrance, a sudden change in bass weight or a tail that ends early. A rest, a drop or a change of instrumentation may be deliberate. These measurements do not assign verse or chorus labels, make edits or determine release readiness.

## Compare repeated passages

> Run transition_map on Mix.wav. Show where the same passage comes back quieter. If there’s a repeat adjustment in transition_preview, give me the two timestamps and the matched A/B files.

The `repeated_passages` list shows up to eight non-overlapping pairs of closely matching passages at different levels. Each entry gives the first and later start times, shared duration, median change in half-second RMS levels and minimum per-channel waveform correlation. A negative change means the return was quieter.

LGMS looks for matching sequences of peak intervals even when neither occurrence starts on a half-second boundary. It estimates the gain difference, then checks the surrounding samples and each active channel. These matches include zero-based `first_frame`, `return_frame` and `frames` values. The frame bounds describe a run of matching samples. They may differ from musical phrase boundaries, particularly around silence.

The half-second grid search still covers similar passages that lack distinctive peaks. Both methods look for at least four seconds of material with a changing volume contour, a level difference around 2.5–12 dB and at least 0.97 correlation in each active channel. The search is bounded and can miss matches. Timing drift, fresh performances and changes in instrumentation can prevent a match. A close match cannot tell you whether the contrast was intentional.

If no abrupt step qualifies for an edit, `transition_preview` can soften the first occurrence of the strongest qualifying quieter return. It uses a linked gain curve with 250 ms tapers, capped at 1.5 dB. The measured gap must shrink by at least 0.3 dB without reversing the balance. The later passage stays untouched in Alternative.wav. A.wav and B.wav have separate overall gains for matched listening. Use `verify_delivery` on a moved delivery to replay the adjustment from the archived input. A successful replay returns `repeat_edit_replayed=true`.

## Audition a smoother level transition

> Run `transition_preview` on Mix.wav. Give me the matched comparison and the time and measured effect of each edit. Keep my original mix.

The tool verifies a local backup and saves **Transition.json**. With a `preview` result, open **Transition/A.wav** and **Transition/B.wav** to hear the original and adjusted versions matched within 0.2 LU. **Transition/Alternative.wav** is the separate 32-bit integer PCM render. To listen blind, give `blind_compare` the backup and Alternative.wav. With an `unchanged` result, read `reason`.

New WAV production jobs also check the original source automatically. See **Report.html** under Arrangement cues, or `transition_preview` in the result. With a separate lead, the preview covers the backing alone. The original production mix, retained choice and GarageBand automation lanes stay untouched. Older queued jobs and project export comparisons skip the preview.

LGMS considers sustained changes of 5–16 dB with similar frequency balance. It searches within half a second of the timeline cue at 1 ms intervals, then checks the stability of the surrounding audio. A smooth gain curve reduces the louder side by up to 2 dB, with a 20 ms taper on the quieter side and a 600 ms taper on the louder side. Both channels use the same gain.

For step edits, the level difference between the adjacent 100 ms windows must shrink by at least 1 dB. The alternative must stay within 0.5 LU of the source and at or below −1 dBTP. Verification replays the edits and checks every output sample. A deliberate drop may lose impact, so compare both before reusing the alternative.

## Keep a preferred transition edit

> Use transition_comparison on my completed WAV job. Give me the blind player without revealing which version changed. If I choose the adjustment, queue a separate revision and keep the previous mix if any technical check fails.

1. Start with a completed `enqueue_production` job with a verified transition preview. Use a regular stereo or mono WAV mix, or a backing WAV with its aligned lead. The first comparison for a separate lead plays the backing alone. Project bounces, editable stem bundles and vocal revisions have their own comparison paths.
2. Run `transition_comparison` with the original job ID and open the returned **Listen.html** locally. The order is random, even if you already heard the labelled pair. Use `blind_choice` only for a genuine listener response. The optional edit is never inferred from loudness.
3. When `transition_choice` is `adjusted`, call `enqueue_transition_choice` with that trial ID. An original preference, tie, neither, missing vote or changed decision cannot submit the edit. A repeat request finds the existing job, including after cancellation. A new job reuses the previous target, saved settings, reference and isolated lead when present. Keep the parent delivery and source WAVs available during processing.
4. Use `review_result` on the new job and read `revision_check`. The proposed full mix must pass its own checks and the comparison against the previous retained mix. A hold returns the previous mix and its premaster. With a separate lead, the previous editable stem session is preserved too. **Report.html** lists each gain change. **ChangeHistory.jsonl** includes the trial ID and decision checksum.
5. Call `transition_comparison` on the revision job to hear the two full mixes in random order, even if the new one was held. That comparison cannot queue another adjustment. A preference for the isolated backing does not guarantee a better full mix.

This optional workflow leaves the original production intact. The adjustment is printed into a new WAV. It does not change a GarageBand automation lane or publish a release.

## Map keys and chords over time

> Run `harmonic_map` on Backing.wav with declared_key set to F# minor. Show where the likely key changes, which passages are uncertain and which triads I should check before arranging a harmony.

The tool reads a local integer PCM WAV at 16 kHz or higher, up to 32 million channel samples. The optional declared key accepts major and minor names with one sharp or flat. The comparison can report a match, a relative or parallel key, or a mismatch. An uncertain overall estimate leaves the relationship empty.

Open **Report.html → Harmonic map** for new productions. The same results are available in `diagnosis.harmonic_map` from `diagnose_audio`, `production_pass` and new queued productions. With separate stems, the map follows the original backing. Otherwise it follows the original mix. The guide and reference never enter the analysis. Existing first-minute estimates remain available separately.

- **Sections** show eight-second estimates with the two strongest major or minor candidates when enough pitch classes are audible. The score margin measures how far apart the two profile correlations are. A gap below 0.09 leaves the key uncertain.
- **Possible changes** require a preceding and a new key each supported by at least two consecutive sections and twelve active seconds. The timestamp marks the start of the new run. A confirmed change in the estimates suppresses the single overall key.
- **Triads** are major or minor hypotheses from two-second windows. Gaps mean the evidence was insufficient. Adjacent identical labels are combined. Times are in seconds and sample frames from the start of the file.

The analysis combines channel power and uses the bundled svedki key profiles. Fixed windows can miss quick chord changes. Altered tuning, overtones, percussion, extended chords and modal music can mislead it. Check the suggestions by ear. They never retune a take or write MIDI into a project.

## Audition a possible hum reduction

> Run `hum_preview` on Lead.wav. Keep the original intact and show me the matched listening pair, affected channels and measured reduction.

Use an integer PCM WAV within the [production limits](#one-pass-production-checks). LGMS creates a local verified backup and saves the decision in **Hum.json**. If the status is `unchanged`, check `reason`. With `preview`, open **Hum-source/A.wav** for the original and **B.wav** for the reduced tone, matched within 0.2 LU. **Alternative.wav** is the separate full-length 32-bit integer PCM take. To listen blind, use `blind_compare` with the backed-up source and Alternative.wav.

New `production_pass` and `enqueue_production` jobs try this automatically for steady tones in the displayed diagnosis. Check **Report.html** or `hum_previews`. **Hum-source** covers the mix or backing and **Hum-vocal** covers the lead. The main production does not use either alternative. Older queued jobs and project revision exports skip this step.

LGMS checks 50 and 60 Hz independently per channel. It requires four or more complete seconds and a quiet, isolated component with nearly constant amplitude and phase across all full seconds. It subtracts 80% of the estimated sinusoid with 50 ms tapers, leaving any incomplete final second alone. Every edited second must show at least 9 dB reduction at the target frequency. The alternative must stay within 0.5 LU of the input and at or below −1 dBTP.

A sustained instrument can pass these checks. Listen for lost bass or changes to the voice before using the separate take in another job. Drifting mains frequencies, harmonics, hiss and intermittent buzz are outside this tool's scope.

## Check what changed

Open **Report.html** and follow the links in **Listen here first**. Up to three windows are chosen from all input findings before the 60-item display limit. LGMS prioritises severity, then distinct issue and track combinations within a severity level, confidence, duration and earlier starts. The returned `diagnosis.listening_order` contains zero-based indices into `findings`. A track with no findings has no suggested timestamps.

For each displayed finding, `outcomes.windows` remeasures the original strongest window at its exact sample position. For a mix this checks the selected master or premaster. For an isolated lead and backing this checks the rendered stems before mastering, even if the listening recommendation later reverts to the original balance. The display identifies the measurement stage. Older reports may lack rechecks.

- For overlap the comparison uses the original lead band. Lead energy too low to evaluate yields an inconclusive result. A smaller gap cannot prove clearer words.
- Lower near-limit sample counts can result from gain reduction alone. They cannot establish that previous clipping was repaired. The 50 or 60 Hz reading still requires listening to determine whether the tone belongs.
- A separate scan of the processed stems checks quarter-second windows across the recording, including windows absent from the input findings. It skips final fragments shorter than 125 ms. A loss of over 6 dB in a stem channel originally above −55 dBFS after accounting for shared gain, or more than 1 dB of additional cancellation or mono loss taking total loss beyond 6 dB, holds the mix for review. The report shows up to 60 warnings. On the first vocal pass, **OriginalComparison/Dry.wav** is retained. A later vocal revision with a hold retains **Revision/Parent.wav**. The processed files remain available for investigation.

## Review production decisions

> Run production_history for my latest completed mix. Explain each attempted edit, which version was kept and why. Show the first flagged times, measured preview levels and whether two consecutive revisions were held.

Use the final completed job ID as `job`. For an automatic balance chain, check `review_status.auto_balance.latest_job` and confirm the job has finished. For a moved delivery pass `folder` and either the original completed job ID or the saved **Production.json** hash as `expected_sha256`. Without either, only internal consistency can be checked.

The tool verifies the current delivery, checks the links between recorded revisions and confirms the last retained audio hash. Earlier measurements come from the history carried with the delivery. It does not replay absent historical files. The result omits local source paths and listener comments.

- `runs` lists the latest 12 recorded runs in chronological order. Set `limit` from 1 to 25 and use `next_offset` as `offset` for the previous page.
- `held_revisions`, `kept_revisions` and `consecutive_holds` cover the whole recorded history. They count revisions, excluding the initial mix and individual mastering trials.
- Each new run includes the final decision, mastering stop reason, trial measurements, matched preview levels and up to three findings per comparison. The `preview_b` field identifies cases where the cumulative preview plays the retained mix while the findings describe a rejected proposal.
- Older records are marked `legacy`. Missing measurements stay unavailable. If a production predates portable history, use its original report.

## Local production report

Open **Mix history** in Report.html and expand **Decision and evidence** for any run. The Attempt column shows the proposed edit. Check the decision for the actual mix kept after all comparisons. A mastering trial can succeed and the later comparison can still restore the previous mix. The technical result never implies listener approval.

**ChangeHistory.jsonl** contains one JSON record per run with UTC timestamps, input hashes, mastering trials, recovery status and the retained audio hash. New stem and vocal revisions carry forward the verified history in the delivery folder. An older parent without a log starts a new history at the first recorded revision. Keep **Revision/ParentHistory.jsonl** with the other files. Use `verify_delivery` with the separately saved manifest hash after moving the folder. The log supports auditing. Restoring an earlier editable version requires its saved session.

For a completed production pass, open the local file returned as `report`. A queued production returns the path from `review_result` after checking the job. For a GarageBand production pass, look under `production.report`. The page does not need a web server. Keep the production folder and associated review folder in their original relative locations. If browser audio playback is unavailable, open the linked WAVs in a local player.

- Start at **Retained for listening**. This can be Candidate.wav, Premaster.wav, the reconstructed Dry.wav, a project baseline or the previous vocal mix in Revision/Parent.wav. The presence of Candidate.wav alone does not mean it passed.
- A vocal job compares the unprocessed stem balance against the mastering selection. A stereo job compares the premaster against the mastering trial, including trials held back for review. The players have visible labels. For randomised listening use blind_compare.
- The measurement table describes the full-level exports. Player levels refer to the matched previews. Input findings use seconds on the audio timeline. Processing history uses UTC stage entry times for this production pass. A previously completed GarageBand export has its own session history.
- The report is a local snapshot. For a queued job rerun review_result before relying on it. The worker checks the page and mastering manifest against the hashes in Production.json. These checks detect accidental changes and do not authenticate a modified set of manifests. Older jobs may have JSON evidence only.

Keep all evidence files private. The HTML uses relative links and contains no scripts. Linked JSON files can include local paths and preferences. Do not share the folder as a public website.


## Recover a disconnected GarageBand pass

For a disposable project test, give `project_mix_pass` or `project_arrangement_pass` a unique `request_id` before starting. Both tools share one project ID namespace per local audio root. Project IDs are separate from audio queue IDs. Ask `project_pass_status` with that ID after a disconnect. Leave `working` empty. Once the ID is bound, an exact retry returns a status report and never sends another edit or export. Changed arguments are rejected. Cancelled jobs remain cancelled.

LGMS records the path after the protective snapshot and before changing the working copy or sending a provider command. A crash during snapshot creation can leave an extra copy without a recorded ID. If lookup reports `found=false`, check recent working copies and confirm the audio root and queue database before starting again. If the journal is missing, ID lookup checks for a single queued project pass pinned to the same edited and baseline paths. A recovered queue entry identifies the job. It cannot certify that every GarageBand action succeeded. Without a match the handoff stays unconfirmed. Inspect the copy and exports locally. If completed work has a recorded manifest hash but the original inputs are offline, use `verify_delivery` with the returned job ID and the new delivery folder if it moved. The protection depends on preserving the original queue database. It does not cover standalone export commands. Live Mac testing remains outstanding.

If Desktop disconnects during `project_mix_pass` or `project_arrangement_pass`, leave the saved files in place. Do not repeat the edit or export. Ask LGMS to locate the existing job.

> Call project_pass_status with no arguments. Find the matching working copy among the ten most recent mixer and arrangement sessions. Call it again with that Edit.band path as working. Report the last recorded stage, any uncertain provider call, the job ID and queue state. Do not change the project.

| Result | Next step |
|---|---|
| `confirmed` | The queue and journal agree. Continue with the existing job ID. |
| `recovered_from_queue` | The queue committed before a complete job ID reached the journal. Use that same ID, including for paused or cancelled work. |
| `unconfirmed` | No matching queued pass was found. Inspect the saved copy and exports locally before deciding what to do. |
| `inputs_verified=false` or conflicting records | Check the original, backup, saved edit and both exports. Preserve every version. |
| `provider_log.state=uncertain` | An action lacks a reliable completion record. Check GarageBand directly. A missing reply cannot establish whether the action happened. |

The status check never controls GarageBand or submits another job. The session list uses journal modification times. An interrupted final journal line is flagged and ignored. If another LGMS process still holds the GarageBand lock, let its operation finish before checking the copy.

New mixer and arrangement jobs pin the snapshot record, original and saved edit. The queue verifies the original and backup against the same fingerprint and rechecks the edit and both exports. Keep those files unchanged through review. Changing a project later can invalidate live queue verification. Keep the separate delivery receipt for `verify_delivery` on an archived audio folder. Jobs created before this update lack the snapshot pin.

## Verify a mixer change after reopening

Use `project_mix_pass` only after enabling the required local routes and checking the server connection. Begin with a saved, closed disposable project under the private audio root. The workflow needs the visualfart open, save, close and export tools plus yuta set_mix. Start the local worker for automatic processing. A stopped queue prevents the run. An idle queue without a worker retains the submitted job until a worker starts.

> Use project_mix_pass on Disposable.band with tracks=[{"track":1,"volume":165}]. Keep the source closed. Report the verified before and after values and job ID. Do not retry an uncertain edit.

The example assumes track 1 is audible and its volume differs from 165. These values are GarageBand slider positions. Use integer volume 0–233 and pan 0–127, with 64 at centre. Track numbers start at 1. Supply only requested changes. The tool does not infer the correct artistic balance.

1. LGMS creates and verifies Backup.band and Edit.band. It opens only Edit.band and exports Baseline.wav via AIFF.
2. It checks that the mixer still matches the baseline before sending one set of requested changes. It checks every row after the change, saves the copy, closes and reopens it, and compares the rows again.
3. It exports Edited.wav and checks the audio format, frame count and unequal PCM hashes. A PCM difference cannot prove audible improvement. The copy remains open.
4. The local worker checks both export hashes before processing Edited.wav. It compares the mastering selection with Baseline.wav using the same level, polarity and mono checks as the full vocal mix review, including overlapping 20 ms checks. A change of more than 4 dB in an active channel after overall level compensation is a review cue. Deliberate creative changes may trigger this conservative check.
5. Call review_result with the job ID. Inspect technical_status, retained, mixer and whole_mix. Report.html includes the pre-edit comparison and verified slider settings. If either mastering or the full comparison needs review or fails, retained points to an unchanged copy of Baseline.wav. The edited GarageBand copy remains available for inspection. A technical pass never establishes artistic superiority.
6. For a fresh randomised pair, call mixer_comparison with the same job ID. This checks both exports and pairs the actual pre-edit bounce with the mastering selection, including a rejected revision if you want to investigate it. Only record a genuine listener response through blind_choice. A vote cannot override a technical hold. For acceptance, the baseline, selection and saved working package must match the recorded mixer session. Subsequent changes to the package can invalidate that evidence.

Do not use an older worker for new project_mix_pass jobs. Stop an idle worker before updating and restart it from the same updated folder. Earlier jobs without a pinned baseline still have mastering checks only.

Mixer.jsonl holds the requested and original controls, UTC epoch times, export hashes and job ID. The ordinary actions.jsonl journal covers provider calls. If interrupted, inspect both and review_status before attempting another operation. Preserve the original and backup. Use restore_copy with the working path for a fresh duplicate. An unresolved session is never replayed automatically.

The per-user writer lock coordinates LGMS processes on this Mac. It cannot prevent someone changing GarageBand manually. Do not touch project controls during the run. The queue emergency stop also blocks subsequent commands in a project pass. It cannot interrupt a GarageBand command in flight. Inspect the active document before continuing.


## Restart before rendering

If the queue worker exits unexpectedly, restart it with your usual authorised command. During startup it checks abandoned jobs before taking new work. A worker that stays alive can also recover a renderer terminated by a signal. A routine renderer error does not trigger this early retry.

- For a first attempt interrupted at `preflight`, `decode` or initial `analysis`, the worker rechecks source hashes and production instructions. Both the original output path and the `-recovered` path must be unused. Even an empty folder or broken symlink blocks this retry.
- An eligible job keeps its ID and receives one more attempt in the `-recovered` folder. The history in `review_status` records the retry. A paused job waits for explicit resume. Cancellation and emergency stop take precedence. With `--once`, run the worker again if a retry remains queued.
- If an interrupted render left partial output, retain the files for inspection. The worker can only continue automatically from a verified master checkpoint or reconcile a completed output. The two-attempt limit covers both recovery paths together.
- These rules apply to local audio jobs. They never repeat GarageBand edits or exports.

## Check a final worker record

The worker records the SHA-256 of the final **Production.json** or standalone **Review.json** in local SQLite before making that file visible. Check `recorded_manifest_sha256` in `review_status` or `review_result`. The value can appear while a job is still running. Wait for `complete` and call `review_result` to verify the files. Older completed jobs without a stored hash return null and retain their original verification checks.

For a production you plan to move, save this hash separately and pass it to `verify_delivery` as `expected_sha256`. The worker record helps detect changes to the output folder. Keep an independent copy of the hash if you also need to detect changes to the queue database.

After a restart, the worker checks an existing final record against the saved hash and revalidates its contents. A matching completed delivery requires no new render. A changed or linked final file requires inspection. An interruption before the final file appears can still use the verified master checkpoint described below. The second attempt writes a separate folder and records its own hash.

## Resume delivery after mastering

After processing a queued production, LGMS records a local SQLite checkpoint at `master_checkpoint`. This stores the job instructions fingerprint, production analysis, decisions and hashes for the review manifest, premaster, candidate, matched previews and any processed stems. It stores no audio in the database.

If delivery stops before Production.json is published, the next worker checks the original inputs and checkpoint files. A valid checkpoint permits one delivery retry under the same job ID. The background worker picks it up automatically. When using `--once`, another invocation may be needed. A paused job remains paused until explicitly resumed. Cancellation and emergency stop take precedence.

- The recovery folder ends in `-recovered`. It contains fresh, hash-checked copies of the completed audio and a new report. Keep both folders until you finish listening.
- The worker repeats the post-master comparison and delivery checks. It never replays a GarageBand edit or starts a second mastering trial during this recovery.
- Check `review_status` for attempts and stage history. A successful recovery includes `restored_master` and `review_result` returns `recovered_from_master=true`. Verify the technical decision and listen before accepting a candidate.
- If a checkpoint is missing, an input or saved asset has changed, the recovery folder is occupied, or a final manifest already exists, automatic delivery retry is withheld. Inspect the original output and queue history. Never overwrite a partial session.

This checkpoint covers the worker stage of enqueue_production and project_mix_pass. Standalone reviews can reconcile a completed output. An interrupted GarageBand action or unfinished mastering render still requires inspection. The recovery tests interrupt a real local audio child process on synthetic WAVs. Mac login and real project recovery require separate validation.


## Playback checks and listener notes

New production passes use the **retained** full-length WAV for every playback check. When a mixer change is rejected, this can be the pre-edit baseline. Older reports used the mastering selection. The labelled A/B previews remain separate, so a trial that was held back is still available for comparison.

Open Report.html and expand Playback simulations. The Playback folder contains six 16-bit WAVs of the same passage, up to 15 seconds long. LGMS chooses the highest total signal energy on a one-second grid and checks the last possible start as well. This can miss quieter details. It does not identify the most memorable hook.

| File | Signal processing | Suggested check |
| --- | --- | --- |
| Headphones.wav | Direct source channels | Hard pans and clicks |
| StudioMonitors.wav | 40 Hz high-pass with delayed crossfeed for stereo sources | Centre stability |
| Earbuds.wav | 150 Hz high-pass to approximate a loose fit | Bass audibility |
| Mobile.wav | Mono, 450 Hz to 6 kHz | Vocal clarity and cancellation |
| Car.wav | Parallel low-pass at 120 Hz to emphasise bass | Low-end masking |
| Room.wav | Three early reflections at 17, 29 and 43 ms | Blurred consonants and transients |

These are approximate signal tests. They do not measure a room, a listener or any particular hardware. Each short file includes a peak trim when necessary and 10 ms fades at cut edges. The reported RMS change is measured against the direct clip after trimming. Silent clips are marked separately. These differences are expected and do not score artistic quality. Use the loudness-matched A/B pair for preference comparisons.

For a completed queued job, listen to the **retained full WAV** on a real device and give your own observation. Call playback_feedback with job, device, note and optionally second (seconds into the full recording). The accepted device labels are monitors, headphones, earbuds, mobile, car, small speakers and other. Keep notes free of personal information. The job history contains the listener-reported observation, device, audio digest and optional timestamp. The tool cannot independently verify what you heard. Never submit an observation generated from the simulations. Notes do not count as blind votes, change preferences or grant publication rights.

## Room reverb

Ask LGMS to render a separate return using a local WAV under the configured audio root.

> Call `convolution_reverb` on Lead.wav. Save Lead-Room.wav with wet_only true, decay_s 1.1, predelay_ms 25 and return_db -18. Report the safety trim and tail length. Leave the original take untouched.

Place both files at the same start time. The return already includes the predelay. To reproduce the combined print, apply the reported `safety_trim_db` to the dry track only, duplicate mono dry audio equally into both channels if needed, and sum at unity without pan compensation. Leave room for the return to decay after the dry track ends. Use `wet_only=false` for a combined print. Check true peak separately before mastering.

The default stereo simulation uses staggered reflections and a damped diffuse tail. For a measured space, supply `impulse` as an authorised same-rate integer PCM WAV of up to eight seconds and omit `decay_s`. Any direct sound and leading silence in that file are included. Stereo inputs use independent left and right convolution. A mono impulse applies to both channels. A mono take through a stereo room yields stereo output.

The return level is relative to total dry signal energy before a shared sample-peak trim. It is independent of LUFS matching. Output is a fresh 32-bit integer WAV, limited to 32 million channel samples including the tail. This is an optional offline render. It leaves GarageBand effect slots and automatic production runs unchanged.

### Audition the room in context

> Call `room_comparison` with source Lead.wav, backing Backing.wav, decay_s 1.1, predelay_ms 25 and return_db -18. Give me the blind player path. Wait for my actual choice before recording a preference.

Omit `backing` to audition a single take or an entire mix. When supplied, the backing must be a separate PCM WAV with the same start, rate and frame count as the take. LGMS sums these at unity before applying common trims, so use already balanced stems. Only the source feeds the effect. The dry mix ends in silence for the duration of the room tail. Mono channels are duplicated when stereo is needed.

Open the returned local Listen.html. Keep the input WAVs, optional impulse, generated files and player unchanged. LGMS randomises the order and verifies that the preview levels differ by at most 0.2 LU. After listening, provide A, B, tie or neither to `blind_choice` with the returned trial ID. The server rechecks file hashes and rebuilds the previews before storing the answer. The result and `listening_history` reveal the mapping and the paths to Dry.wav, Room.wav and Return.wav after a vote. A vote does not approve release or change production defaults.

To reconstruct Room.wav, sum Dry.wav with Return.wav after applying only `bus_trim_db` to Return.wav. Dry.wav already includes both the safety and bus trims. The two preview WAVs have separate loudness adjustments for listening and are unsuitable for reconstruction.

### Learn from personal room choices

Each new room trial captures the locally saved style when the comparison starts. Keep it consistent across related sessions. If no style is saved, the trial uses the empty style. After answering several trials, ask for a report using the same room settings.

> Call `room_preferences` with with_backing true, decay_s 1.1, predelay_ms 25 and return_db -18. Show the counts, excluded comparisons and recommendation for my current style.

The tool checks up to 12 accepted personal comparisons, newest first. Use `style` to query a previous style and `with_backing=false` for trials without a separate backing. For a measured room supply the original impulse WAV or a byte-identical copy. Keep the original trial files in place. The report checks receipts, replays the matched previews and counts repeated decoded takes, backing tracks or identical mixes only once. Older trials without a recorded style and predelay are listed as unscoped. Changed or missing evidence cannot support a recommendation.

A dry or room recommendation needs at least three choices for that option and at least 75% of all counted answers, including ties and neither. Otherwise the recommendation is null. This is personal guidance for the next render. It does not change defaults, approve releases or establish independent listener preferences.

### Use room preferences in a new production

> Call `prepare_room_session` on source Lead.wav with backing Backing.wav, decay_s 1.1, predelay_ms 25 and return_db -18. Use my saved style and queue_production true. Tell me which version was selected and why, then follow the returned production job through verification.

Use aligned mono or stereo integer WAVs of at least one second at 16–192 kHz. The optional backing should already balance with the take at unity. Omit it to treat an entire mix. The rendered session must fit 32 million channel samples including the room tail. The tool uses the same settings as `room_comparison`. It excludes trials using the new source or backing when learning. Repeated sessions create independent copies.

LGMS verifies backup copies and builds an editable MixSession.json containing the take, optional backing and a final return track. The dry version keeps that track muted. Both versions include space for the full decay. The room version is tried only with a matching verified preference. Its comparison uses loudness-matched A.wav (dry) and B.wav (room), with a maximum difference of 0.2 LU. These diagnostic files have fixed labels. A shorter silent ending from the added decay is expected. Other technical warnings, a room peak over −1 dBTP, or an unavailable comparison keep the return muted. A dry selection still needs mastering and listening review.

The local RoomSession.json records file hashes, the decision, trial IDs and any comparison measurements. Keep the report and session folders together for reference. Use `verify_stem_session` with the selected session and checksum before editing. The default `queue_production=false` prepares files only. When explicitly enabled, the tool passes the selected session checksum into the existing queue. The worker must be running to process it. The preparation step runs in the calling process before the job is queued. It does not edit a GarageBand project or approve publication.

### Verify a queued room production

When you use `prepare_room_session` with `queue_production=true`, keep the preparation and editable session folders intact until processing finishes. This direct handoff pins the decision to the submitted session. Independently queuing a MixSession.json later submits only the editable mix.

The completed delivery includes the unpadded take in Room/source.wav and any Room/backing.wav and Room/impulse.wav inputs. When the technical comparison succeeded, Room/A.wav is the dry preview and Room/B.wav is the room preview. These are diagnostic mixes before mastering. The final editable track contains the return even when muted. Report.html links the backup audio and available previews. Keep this folder private.

Call `verify_delivery` with the job ID to check the delivery against the worker's saved hash, including the room files, session controls and return checksum. For a moved delivery include its new folder under the audio root. Call `production_history` with the same arguments to see the selected version, settings, reasons, personal vote counts and trial IDs. These record the decision at submission and do not constitute new listener votes.
