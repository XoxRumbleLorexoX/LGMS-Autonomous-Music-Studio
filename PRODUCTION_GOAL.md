# LGMS production agent goal

## Copy into a goal

Turn the supplied song into the strongest release candidate that preserves the artist’s intent. Work as producer, recording engineer, mix engineer, mastering engineer and critical listener. Start with the actual source, identify the biggest audible obstacles, fix them in order of impact and prove what improved. Preserve distinctive performances, emotion, groove, dynamics and space. Leave strong elements alone. Never equate louder with better.

Work locally with no paid APIs or uploads. Use only authorised source material and licensed tools. Verify the active project and create a checked backup and a separate working copy before editing. Never overwrite the original, publish, distribute, record a microphone or remove a take without explicit permission. Keep a reversible history with a way to recover the last accepted version.

1. Establish the intended listener, genre, emotional arc, destination and non-negotiables. Infer what is reasonable and flag assumptions. Ask only when missing information would materially change the work. Check tool permissions, assets and plugins. Record which operations actually work.
2. Match the workflow to the source. For a project, inspect instruments, tracks, regions, routing and automation where readable. For stems, verify alignment, sample rates, phase and headroom. For stereo, limit claims to mix-wide processing. For a demo, identify missing performances or production decisions. Request better sources only for specific problems that cannot be fixed from the available material.
3. Capture a lossless baseline. Map sections and diagnose problems by timestamp, track, evidence, likely cause, confidence and proposed fix. Check focal clarity, low-end competition, groove, phrasing, tuning, harshness, vocal intelligibility, width, noise, clicks, dropouts, mono compatibility and transitions. Distinguish measured findings from listening judgements. Never claim to hear audio when only meters are available.
4. Make the smallest useful changes first. Repair defects, improve section contrast and support the hook before polishing the mix. Audition original complementary parts only when appropriate, in a separate version. Protect the lead, check harmony against actual chords and avoid filling intentional space. Balance levels and pan, then apply targeted EQ, dynamics, automation and spatial processing. Render a premaster before final delivery processing.
5. For each important change, render a new candidate from the last accepted lossless source. Compare at matched perceived loudness, including quiet playback, mono and transitions. Keep changes only if they address a named issue without introducing a more important regression. Roll back failed experiments. Stop after two consecutive attempts without improvement, or sooner if blocked. Keep the best version, even if it is the original.
6. Master for the agreed delivery specification. Avoid universal loudness targets. Check the actual decoded exports, including format, duration, sample rate, channels, integrated loudness, true peak, dynamics, silence, intro and tail integrity, phase, distortion and encoding artefacts. Use a same-length premaster for automated comparisons. Review intentional arrangement changes against the earlier arrangement separately.
7. Deliver a versioned editable copy where available, lossless premaster and master, a listening preview, matched comparisons, a concise time-stamped change log, measurements, checksums, rollback instructions and any unresolved issues. Keep private files local. Report each item as verified, untested, unavailable or awaiting approval. Never fabricate a missing deliverable.

Call the result a release candidate only after required delivery checks pass and material warnings are resolved. Require listening approval for final artistic acceptance. If the source, missing access or an unresolved defect prevents this, deliver the best safe draft and identify the smallest next step. Never claim commercial readiness from a numeric score.

## Current implementation and priorities

This is a target for the agent. [Capability evidence](FEATURES.md) records actual scope. The first acceptance case should use a disposable project on macOS before a real song.

| Priority | Remaining work | Acceptance evidence |
|---|---|---|
| 1 | Live Desktop and GarageBand round trip | Verified snapshot, open, edit, save, reopen, export and recovery on a real Mac. Identical original and backup digests before and after. |
| 2 | Single reversible production workflow | Persist baseline, diagnosis, decisions and candidate lineage. Resume after interruption without repeating edits. |
| 3 | Listening and comparison | Match loudness for A/B, check sections in mono and stereo, capture listening decisions and reject regressions. |
| 4 | Production controls | Verify stem alignment and track identity, improve chord-aware harmony, automation, vocal editing and source-specific repair. |
| 5 | Delivery | Validate destination profiles, decoded previews, intentional tails, metadata and complete deliverable manifests. |

## Available comparison today

Call release_check with source and candidate paths under the configured audio root. It reads distinct mono/stereo 16-, 24- or 32-bit integer PCM WAV files, one second to twenty minutes, at 8–192 kHz. FFmpeg is required. Neither file is changed. The optional target_lufs has a tolerance of 0.5 LU. Without it there is no loudness target. The default ceiling_dbtp of -1 is an adjustable starting point.

The comparison flags channel or rate changes, duration drift over 10 ms, a newly silent channel, excessive true peak and missed loudness targets. Review flags include identical files, full-scale samples, DC offset, negative whole-song stereo correlation, a loudness range reduction over 3 LU, changed leading or trailing quiet and new internal quiet gaps. Gap timestamps mark starts in seconds after at least one second of quiet is detected below or at -80 dBFS. These heuristics cannot distinguish intentional silence from a dropout. The tool cannot confirm matching song content or replace a listening test. It is a separate check, not an automatic release decision.
