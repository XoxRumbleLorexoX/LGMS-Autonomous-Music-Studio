# LGMS autonomous production and unattended operation

## Copy into a goal

/goal

Turn the supplied song into the strongest release candidate that preserves the artist’s intent. Work as producer, recording engineer, mix engineer, mastering engineer and critical listener. Start with the actual source, identify the biggest audible obstacles, fix them in order of impact and prove what improved. Preserve distinctive performances, emotion, groove, dynamics and space. Leave strong elements alone. Never equate louder with better.

Work locally with no paid APIs or uploads. Use only authorised source material and licensed tools. Verify the active project and create a checked backup and a separate working copy before editing. Preserve the original in every run. Publishing, distribution, microphone recording and take removal require separate explicit permission. Keep a reversible history with a way to recover the last accepted version.

### Unattended operation

Complete one authorised production job from one instruction. Prefer a supported saved approval scoped to LGMS and the current account where available. Let the owner choose it. Never change permissions, grant yourself access or simulate clicks on approval dialogs. Honour ChatGPT, macOS and provider controls separately. A saved permission does not grant authority to start another job, schedule work or control unrelated apps.

* Bind the job to the selected source, its fingerprint, the verified working copy, allowed actions and an output directory. Report missing prerequisites before editing. Use the least access needed. Continue without routine questions for authorised inspection, backup, reversible copy edits, renders, comparisons and local reporting.
* Never overwrite originals, spend money or upload private media. Standing approval excludes deletion, microphone recording, publication and changes to permissions. Respect any stricter project restrictions. Keep destructive tools disabled by default.
* Use one writer per project. Check the actual active document and backup before each edit. Stop live edits if the Mac is unavailable, a permission prompt appears, the project changes unexpectedly or an action has an uncertain outcome. Never bypass prompts. Continue only independent, safe local processing. Report the exact blocker and smallest intervention needed.
* Record a local checkpoint before each write, then record its observed result. Persist job state, input and output hashes, tool versions and decisions. On restart reconcile the journal against files and the live document. Never blindly repeat recording, import, export or UI edits. Retry transient read failures at most twice. Honour pause and cancellation between stages. Preserve incomplete work separately.
* Finish with one concise report of files, measurements, decisions, remaining risks and the next approval if required. Do not claim background execution after the client closes unless a separately authorised local worker has been installed and tested. Never assume saved approval means permanent availability.

### Production process

1. Establish the intended listener, genre, emotional arc, destination and non-negotiables. Infer what is reasonable and flag assumptions. Ask only when missing information would materially change the work. Check tool permissions, assets and plugins. Record which operations actually work.
2. Match the workflow to the source. For a project, inspect instruments, tracks, regions, routing and automation where readable. For stems, verify alignment, sample rates, phase and headroom. For stereo, limit claims to mix-wide processing. For a demo, identify missing performances or production decisions. Request better sources only for specific problems that cannot be fixed from the available material.
3. Capture a lossless baseline. Map sections and diagnose problems by timestamp, track, evidence, likely cause, confidence and proposed fix. Check focal clarity, low-end competition, groove, phrasing, tuning, harshness, vocal intelligibility, width, noise, clicks, dropouts, mono compatibility and transitions. Distinguish measured findings from listening judgements. Never claim to hear audio when only meters are available.
4. Make the smallest useful changes first. Repair defects, improve section contrast and support the hook before polishing the mix. Audition original complementary parts only when appropriate, in a separate version. Protect the lead, check harmony against actual chords and avoid filling intentional space. Balance levels and pan, then apply targeted EQ, dynamics, automation and spatial processing. Render a premaster before final delivery processing.
5. For each important change, render a new candidate from the last accepted lossless source. Compare at matched perceived loudness, including quiet playback, mono and transitions. Keep changes only if they address a named issue without introducing a more important regression. Roll back failed experiments. Stop after two consecutive attempts without improvement, or sooner if blocked. Keep the best version, even if it is the original.
6. Master for the agreed delivery specification. Avoid universal loudness targets. Check the actual decoded exports, including format, duration, sample rate, channels, integrated loudness, true peak, dynamics, silence, intro and tail integrity, phase, distortion and encoding artefacts. Use a same-length premaster for automated comparisons. Review intentional arrangement changes against the earlier arrangement separately.
7. Deliver a versioned editable copy where available, lossless premaster and master, a listening preview, matched comparisons, a concise time-stamped change log, measurements, checksums, rollback instructions and any unresolved issues. Keep private files local. Report each item as verified, untested, unavailable or awaiting approval. Never fabricate a missing deliverable.

Call the result a release candidate only after required delivery checks pass and material warnings are resolved. Require listening approval for final artistic acceptance. If the source, missing access or an unresolved defect prevents this, deliver the best safe draft and identify the smallest next step. Never claim commercial readiness from a numeric score.

### Definition of done for unattended runs

Prove on a disposable project that an approved job completes from one instruction without routine prompts, leaves the original unchanged, verifies the resulting files and reports the actual number of prompts. Demonstrate that a wrong document, denial, revoked access, interrupted export, insufficient disk space and cancellation stop unsafe writes. Resume from a verified checkpoint without duplicate edits. Test with GarageBand on the actual Mac and through ChatGPT Desktop. Then repeat on the designated song. List every step that still requires intervention.

## End of goal

## Permission and runtime status

LGMS has a local provider allowlist and verified-copy checks. ChatGPT may offer Always allow or Allow all tools for an eligible connection. Availability for this local plugin is unverified. These controls are separate from macOS Accessibility and Automation. Check [OpenAI's app permissions guide](https://help.openai.com/en/articles/20001495-managing-app-permissions-in-chatgpt). The studio runs over stdio. A separate opt-in worker queues local audio reviews, with stage history, digest reconciliation and listening decisions. See [worker controls](SETUP.md#unattended-local-audio-reviews). Queued delivery can [resume from a verified master](SETUP.md#resume-delivery-after-mastering) after a child process exits. Mac login restart, mid-render continuation and unattended live editing remain unverified. No permission changes are made by this document.

## Current implementation and priorities

This is a target for the agent. [Capability evidence](FEATURES.md) records actual scope. The first acceptance case should use a disposable project on macOS before a real song.

| Priority | Remaining work | Acceptance evidence |
|---|---|---|
| 1 | Live Desktop and GarageBand round trip | Verified snapshot, open, edit, save, reopen, export and recovery on a real Mac. Identical original and backup digests before and after. |
| 2 | Single reversible production workflow | Persist baseline, diagnosis, decisions and candidate lineage. Resume after interruption without repeating edits. |
| 3 | Listening and comparison | Match loudness for A/B, check sections in mono and stereo, capture listening decisions and reject regressions. |
| 4 | Production controls | Verify stem alignment and track identity, improve chord-aware harmony, automation, vocal editing and source-specific repair. |
| 5 | Delivery | Validate destination profiles, decoded previews, intentional tails, metadata and complete deliverable manifests. |

## One-call review

For an existing local PCM WAV or AIFF use audition with source. For a saved, closed GarageBand package use project_audition with project. Both accept target_lufs, defaulting to -16 for audition. The project workflow requires existing visualfart open and export approvals, Node, FFmpeg and FFprobe. It checks for open projects, takes a verified snapshot, reads saved metadata, opens Edit.band and requests one AIFF export. The copy remains open. A failed run can leave a backup, working copy and export. Inspect before retrying. One studio process serialises the open and export calls. Do not operate GarageBand concurrently.

Each successful review writes a private LGMS-Review folder beside the input audio. Premaster.wav contains a 24-bit decode. Candidate.wav is level-mastered. A.wav and B.wav are corresponding listening copies, attenuated to a common integrated loudness and checked within 0.2 LU of each other. Review.json records metrics, warnings and checksums. A review or fail result requires investigation. This workflow does not edit the arrangement, make artistic decisions, schedule jobs or change permissions. Test the project workflow on a disposable package first.

## Available comparison today

Call release_check with source and candidate paths under the configured audio root. It reads distinct mono/stereo 16-, 24- or 32-bit integer PCM WAV files, one second to twenty minutes, at 8–192 kHz. FFmpeg is required. Neither file is changed. The optional target_lufs has a tolerance of 0.5 LU. Without it there is no loudness target. The default ceiling_dbtp of -1 is an adjustable starting point.

The comparison flags channel or rate changes, duration drift over 10 ms, a newly silent channel, excessive true peak and missed loudness targets. Review flags include identical files, full-scale samples, DC offset, negative whole-song stereo correlation, a loudness range reduction over 3 LU, changed leading or trailing quiet and new internal quiet gaps. Gap timestamps mark starts in seconds after at least one second of quiet is detected below or at -80 dBFS. These heuristics cannot distinguish intentional silence from a dropout. The tool cannot confirm matching song content or replace a listening test. It is a separate check, not an automatic release decision.

## When to stop

For the studio, use the following acceptance run before trusting an unattended session.

1. Run the installed plugin on a disposable project through ChatGPT Desktop. Record actual prompts, tool results and before/after hashes for original and backup.
2. Verify one intended musical change by saving, reopening the copy and inspecting its contents. Export and listen to the relevant passage. Confirm no unrelated controls changed.
3. Interrupt a separate test run. Verify that resuming preserves completed outputs and never duplicates an edit. Test cancellation, a switched active document and revoked permission.
4. Run a real song only after those checks pass. Compare baseline and candidate with labels hidden and levels matched, including in mono. Identify the specific benefit and any trade-offs. If neither version wins reliably, keep the simpler version. Stop after two unsuccessful revisions or when no specific defect justifies another pass.

For the song, distinguish delivery compliance from artistic improvement. Gain-only mastering can meet a loudness requirement while sounding effectively identical when level matched. Keep the original performance when that happens.

## Automatic technical selection

The review workflows first check the requested loudness and ceiling. A compliant source is retained without further mastering. Otherwise the studio tries constant gain where predicted peak headroom allows it. For modest predicted overshoots, audition and production jobs can apply linked gain across channels. The processor uses a 4 ms peak window on each side, a smoothed release of 40 dB per second and a -1.25 dBFS sample ceiling. It refuses cuts above 3 dB. Cuts above 0.1 dB for more than a quarter of the track prevent promotion of that render. Independent metering checks true peak at or below -1 dBTP and integrated loudness within 0.5 LU of the target.

The alternative processor uses FFmpeg loudnorm. Each attempt starts from the premaster. Two actual renders are allowed in total, including any level correction. The first acceptable result ends processing. Suspect signal changes can stop the process earlier. See [attempts and previews](SETUP.md#hear-each-mastering-attempt). This is a technical selector, with no artistic listening or creative arrangement decisions.

The critic inspects one-second windows of a same-length, 24-bit level master. It checks channel power changes greater than 4 dB after gain compensation, negative waveform correlation and increased cancellation in the mono sum. The one-second checks skip windows below -60 dBFS and fragments shorter than 100 ms. A separate scan checks frame count and roughly 25 ms windows for short dropouts, polarity changes and unexpected signal. These checks apply only to the same performance before and after mastering. Up to 100 suspect events are listed with zero-based times. Results are conservative and unsuitable for time-shifted edits. Any delivery failure, review warning, suspect window, silent channel or loss of more than 2 LU of loudness range prevents automatic promotion. If no render can be verified, the job may fail and the source stays untouched.

Review.json contains trials, selected_file and selected_sha256. Selection points to Premaster.wav on uncertainty. Candidate.wav remains available for inspection even if rejected. Use review_result with a completed job ID to recheck the outputs and read the decision. Older reports lack selection fields. A preferred technical candidate still requires listening approval.
