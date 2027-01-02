![LGMS Autonomous Music Studio](docs/studio.svg)

<div align="center">

**[Install on Mac](SETUP.md#installation) · [Update LGMS](SETUP.md#update-an-existing-installation) · [Connect Desktop](SETUP.md#chatgpt-desktop) · [Explore all 110 capabilities](FEATURES.md)**

</div>

# LGMS Autonomous Music Studio

Take a vocal and a backing track, make a new mix, then hear exactly what changed at the same listening level. LGMS runs the audio work on your computer and exposes it through one local MCP server.

> **Development preview** &nbsp; The audio workflow runs against synthetic test files. Live GarageBand control and the ChatGPT Desktop connection still need verification on a Mac. Start with disposable material.

## Find what needs attention

> Run `diagnose_audio` on `Mix.wav`. Give me the three most important places to listen, the evidence for each and what to check. Leave the audio untouched.

For separate stems, supply the backing as `source` and the isolated lead as `vocal`. Open **Listen here first** in the production report for up to three priority timestamps. [Compare before and after](SETUP.md#check-what-changed) in the same passage and frequency band.

**Revising a vocal?** [Compare a selected take with the previous balance](SETUP.md#check-a-revision-against-the-previous-mix). Current guided productions keep both sessions and their premasters together.

**Revising a stem mix?** [Reopen either balance](SETUP.md#reopen-or-roll-back-an-editable-revision) from a new revision folder. The report links to the retained controls first and keeps the alternative available.

## Try a mix in one request

With the [local plugin enabled](SETUP.md#chatgpt-desktop), put two aligned PCM WAVs in your private audio folder. Use an instrumental with no lead vocal and an isolated vocal of the same length and sample rate.

> Run `production_pass` on `Backing.wav` with `Lead.wav` as the vocal. Keep both inputs untouched. Show me where the balance changed, flag anything that needs listening and give me the matched previews.

| Open this | What to listen for |
| --- | --- |
| **OriginalComparison/A.wav** and **B.wav** | A sums the supplied stems at their original balance. B includes vocal processing, backing adjustments and the selected mastering result. Levels are matched within 0.2 LU. |
| **[ReferenceComparison/](SETUP.md#compare-with-a-local-reference)** | Supply an authorised reference WAV to hear it alongside the retained mix, matched within 0.2 LU. |
| **[MixSession.json](SETUP.md#edit-a-local-stem-mix)** | Change levels, balance, mutes and volume automation on the processed stems. Save a new mix and verify it sample by sample. |
| **[OriginalComparison/Editable/](SETUP.md#when-a-vocal-production-keeps-the-dry-balance)** | When the dry balance wins, reopen it with the original backing and lead. The processed mix remains available separately. |
| **Lead.wav** and **Backing.wav** in the output folder | Solo the processed parts or sum them at unity to rebuild **VocalMix.wav**. |
| **Mono.wav**, **Quiet.wav**, **SmallSpeaker.wav** | Check the retained version for disappearing layers, buried vocals and weak midrange. |
| **[Playback/](SETUP.md#playback-checks-and-listener-notes)** | Hear the same passage through six simulated playback conditions. Record real device observations separately with `playback_feedback`. |
| **[Report.html](SETUP.md#local-production-report)** | Play matched previews locally, compare delivery measurements and find the retained audio, decisions and rollback instructions. |
| **[Listen/](SETUP.md#hear-flagged-changes)** | Jump to a flagged change in a short before-and-after pair. Compare stereo and mono when a part disappears in mono. |
| **[ChangeHistory.jsonl](SETUP.md#review-production-decisions)** | Ask `production_history` which edits survived, why a previous mix was restored and where to listen. |
| **[Inputs/](SETUP.md#recover-production-inputs)** | Find verified, untouched WAV copies. Use `restore_inputs` for the editable session and room backups. A separately saved manifest checksum also allows recovery without the queue database. |
| **Production.json** | Inspect the technical decision, timestamps, input fingerprints and the version retained for comparison. |

**Want LGMS to learn when to leave the dynamics alone?** [Teach mastering preferences](docs/stereo-check.md#personal-mastering-preferences) with blind comparisons. Use `learn_mastering=true` on a direct master, a production job or a GarageBand project pass to hold processing you consistently reject. Project passes save the preferences before opening a copy.

**Prefer a blind test?** Compare [either mastering attempt](SETUP.md#hear-each-mastering-attempt) with the premaster using `mastering_comparison` on a completed job. For other material, give `blind_compare` two aligned exports. Open the local player, switch between randomised versions and record A, B, tie or neither with `blind_choice`. [Listening guide →](SETUP.md#blind-listening)

**Want LGMS to remember your taste?** LGMS [rechecks personal comparisons](SETUP.md#how-personal-comparisons-are-checked) and skips repeated audio. Use [personal vocal trials](SETUP.md#personal-vocal-trials) to hear the supplied stem balance against the processed mix before mastering. You can ask LGMS to use that history on one song or save it as a preference for future jobs.

## Try two arrangements

> On the verified editing copy, run `region_arrangement` on MIDI region 1 in C major with `feel="compare"`. Give me the blind player and keep both arrangements separate from my project.

Use a saved block-chord region in a fixed-tempo 4/4 project. Substitute your own key and region number. LGMS checks sustained chords beat by beat, leaves unclear passages empty and builds separate bass, plucked and drum parts where supported. It creates two editable MIDI alternatives and a level-matched comparison using synthetic sounds. [How to audition and personalise arrangements →](SETUP.md#compare-accompaniment-ideas)

**Check a performance before quantising.** Ask “Run `region_timing_review` on MIDI region 1 of the verified working copy. Show me the largest timing differences and where to audition them.” Use `grid="triplet"` for triplets. For an editable comparison, ask `region_timing_alternative` to move isolated outliers halfway towards your usual timing. [Audition the MIDI pair](docs/timing-review.md#audition-a-timing-alternative) or [test a timing edit on a disposable GarageBand copy](docs/timing-review.md#try-an-editable-timing-copy).

**Working with broken chords?** Set `allow_arpeggios=true` for repeated four-note figures. Review the [inferred chords and limits](docs/swing.md#repeated-arpeggios) before editing a copy.

**Try a swing arrangement.** Set `feel="swing"` to hear triplet offbeats, quieter hi-hat responses, bass pickups into chord changes and a short snare fill every fourth bar. Try `compare_swing` to hear it against the sparse version in random order. [Swing and listening preferences](docs/swing.md)

## Choose your starting point

| You have | Start with | What LGMS can do |
| --- | --- | --- |
| A WAV with uneven bass or treble | `multiband_compress` | Split the spectrum into 2–5 bands. Set attack, release and maximum reduction separately, then check when each band worked. [Example](docs/multiband.md) |
| A moved mixer or arrangement delivery | [`restore_delivery_project`](SETUP.md#restore-an-archived-garageband-project) | Recover the retained, original or edited GarageBand project into a fresh session using a saved receipt. |
| A production folder you’ve moved or backed up | [`verify_delivery`](SETUP.md#verify-an-audio-delivery) | Check the audio, previews, report and input copies against a saved receipt or the worker’s recorded hash. Find the retained mix even when a revision was rejected. |
| 2–16 aligned WAV stems | [`mix_stems`](SETUP.md#edit-a-local-stem-mix) | Build a portable, editable LGMS session. Reopen it locally and render a new balance while keeping each earlier version. |
| A session to take into another DAW | [`export_session_stems`](SETUP.md#print-stems-for-another-daw) | Print aligned 24-bit WAVs with gain, balance, mutes and automation applied. Check their sum against the saved session mix. |
| An archived stem export | [`verify_exported_stems`](SETUP.md#verify-an-archived-stem-export) | Rebuild the sum and check it against the included session mix, even if the original session has moved. |
| Several rounds of stem edits | [Hear the whole chain](SETUP.md#hear-the-whole-revision-chain) | Compare the retained mix with the starting version and catch changes that accumulated across edits. |
| A history of blind balance comparisons | [Personal balance settings](SETUP.md#learn-from-personal-balance-comparisons) | Opt into smaller dips when you consistently prefer the earlier mix. |
| A lead and several backing tracks | [One-submission balance trial](SETUP.md#automatic-balance-from-one-submission) | Rank competing tracks, test one edit at a time and compare each revision with the retained mix |
| A saved LGMS mix | [`enqueue_production` with MixSession.json](SETUP.md#produce-an-editable-stem-session) | Verify the balance before mastering, then deliver the editable session, individual stems, previews and technical report together. |
| A lead buried by another track | [`stem_balance_review`](SETUP.md#check-a-lead-against-a-backing-track) | Find competing passages and try a small volume dip in each on a copy |
| A balance change to try | [`enqueue_stem_revision`](SETUP.md#compare-a-stem-revision) | Test new controls against the previous mix, keep a fallback and hear the change blind. |
| A note that disappears after an edit | [Short audio checks](SETUP.md#check-brief-dropouts-and-mono-cancellation) | Find sudden dropouts or new mono cancellation in matched revisions. Review the flagged time range and keep the earlier mix. |
| A mix ready for a separate master WAV | [`master_bounce` or `export_master`](docs/stereo-check.md#direct-masters) | Save a matched listening pair and render history. If a trial fails the comparison, the master filename stays unused. |
| A finished stereo bounce | [`audition`](SETUP.md#export-and-master-a-copy) | Measure loudness and true peak. Keep the premaster if a level adjustment appears to reverse the stereo image or alter width or balance. [How the check works](docs/stereo-check.md) |
| A mix with abrupt transitions | [`transition_map`](SETUP.md#find-transitions-and-quiet-gaps) | Find sustained changes in level or frequency balance and locate internal quiet gaps on the timeline. |
| A passage that comes back quieter | [`transition_preview`](SETUP.md#compare-repeated-passages) | Locate copied passages between grid markers and hear both occurrences before and after a gentle level adjustment. |
| A transition edit you want to keep | [`transition_comparison` and `enqueue_transition_choice`](SETUP.md#keep-a-preferred-transition-edit) | Choose blind, then compare a fresh production against the previous mix. A technical regression keeps the previous version. |
| A sudden jump in volume | [`transition_preview`](SETUP.md#audition-a-smoother-level-transition) | Hear a short gain adjustment on a separate copy and compare the level change before and after. |
| A mix or backing with an uncertain key | [`harmonic_map`](SETUP.md#map-keys-and-chords-over-time) | See likely triads, competing key estimates and possible changes across the track. |
| A steady low buzz | [`hum_preview`](SETUP.md#audition-a-possible-hum-reduction) | Audition a reduction at 50 or 60 Hz on a separate copy and check whether the tone belongs to the music. |
| A lead that needs a supporting voice | [`production_pass` with harmony](SETUP.md#include-a-harmony-in-a-production-pass) | Deliver an editable MIDI third alongside the mix. Hear a synthetic guide with the backing and compare at matched loudness. |
| An isolated lead, optionally with a guide take | [`vocal_review`](SETUP.md#review-a-vocal-take) | Locate sustained pitch offsets and compare voiced entrances against a guide. Both recordings stay untouched. |
| Separate vocal phrases and an aligned guide | [`timing_preview`](SETUP.md#audition-a-timing-alternative) | Move early or late phrases on a copy, preserving their samples and the total duration. Requires digital silence around the phrases. |
| A completed job with a vocal alternative | [`vocal_edit_comparison`](SETUP.md#hear-a-vocal-edit-with-the-backing) | Hear the original and edited lead over the same backing in random order, matched within 0.2 LU. |
| A vocal edit you preferred in a blind trial | [`enqueue_vocal_choice`](SETUP.md#mix-the-take-you-chose) | Mix the chosen take in a separate job with the previous settings. Keep the previous mix if checks flag a regression. Hear both versions with `vocal_revision_comparison`. |
| A sustained vocal and an aligned guide | [`pitch_preview`](SETUP.md#audition-a-pitch-alternative) | Try small pitch changes on an isolated copy. Compare matched previews and keep the main mix untouched. |
| An isolated vocal and backing | [`production_pass`](SETUP.md#one-pass-production-checks) | Reduce short sibilant bursts, [make room for the lead](SETUP.md#make-room-for-the-lead) in competing frequency bands and export separate stems. |
| A stereo mix that disappears in mono | [`polarity_preview`](SETUP.md#check-stereo-cancellation-in-mono) | Audition a possible right-channel inversion in stereo and mono on a verified copy. |
| Two simultaneous captures of one performance | [`align_captures`](SETUP.md#align-two-captures) | Check for a stable delay and audition an aligned pair with both tails intact. |
| Two recorders that gradually lose sync | [`drift_preview`](SETUP.md#check-for-clock-drift) | Estimate linear clock drift, verify a corrected pair and audition the combined captures at matched loudness. |
| A saved GarageBand project | [`snapshot`](SETUP.md#first-trial) | Create and verify backup and edit copies. Test live controls on the edit copy only. |
| A prepared disposable GarageBand session | [`arrangement_preflight`](SETUP.md#test-an-editable-arrangement-copy) | Test named MIDI regions, then build an experimental editable **Edit.band** with `arrangement_copy`. Live Mac validation pending. |
| A disposable mixer test | [`project_mix_pass`](SETUP.md#verify-a-mixer-change-after-reopening) | Check a mixer edit after reopening the duplicate. Compare the final render with the pre-edit bounce using `mixer_comparison`. Live Mac validation pending. |
| A saved MIDI region | [`region_harmony`](SETUP.md#saved-projects-and-local-harmony-layers) | Explore complementary parts as separate MIDI files. Audition them before arranging. |
| Several local exports | [`enqueue_production`](SETUP.md#queue-a-full-audio-production-pass) | Queue WAV jobs, pause or cancel them and [recover interrupted delivery](SETUP.md#resume-delivery-after-mastering) from a verified master. |

**Lost a reply while queueing audio?** [Reuse the original request ID](SETUP.md#retry-a-queue-request-after-a-disconnect) with `submission_status` to find the job without starting a second render.

**Lost a GarageBand export response?** Give `project_audition`, `project_production_pass` or `export_master` a unique `request_id` before starting. [Check the existing export](docs/export-recovery.md) with `export_request_status` before trying again.

**Desktop disconnected during a mixer or arrangement pass?** [Find the existing job](SETUP.md#recover-a-disconnected-garageband-pass) with `project_pass_status` before attempting another edit.

**Testing editable projects?** Run `.venv/bin/python make_trial.py` from an installed checkout to create a disposable four-bar MIDI starter. [Prepare it in GarageBand and check the copy](SETUP.md#test-an-editable-arrangement-copy) before using personal material.

**Want an editable room effect?** [Render a stereo reverb stem](SETUP.md#room-reverb) using a simulated room or your own local impulse response. Use `room_comparison` to audition the effect over your backing in a randomised, loudness-matched A/B test. Ask `room_preferences` whether your past choices favour that setting or the dry mix. [Prepare an editable session](SETUP.md#use-room-preferences-in-a-new-production) with `prepare_room_session`. It keeps the return muted unless your preferences and the technical checks support using it.

## Get running on macOS

**Already installed? Keep the plugin.** The ZIP launches the code in your local checkout. For routine updates, finish active jobs, [stop the worker](SETUP.md#update-an-existing-installation) and quit ChatGPT Desktop. From the same installation folder run

```bash
bash update-macos.sh
```

[Optional daily update checks](SETUP.md#optional-update-checks-at-login) show the last branch comparison in `studio_health`. Once this updater is installed, future updates test the fetched commit in a temporary checkout before changing your installation. If an install command fails, LGMS attempts to restore the previous source and Python environment. [Recover an interrupted update](SETUP.md#update-an-existing-installation). Reopen Desktop and ask LGMS to run `studio_health` with `inventory=true`. Check that `startup_revision` and `checkout_revision` both match the installed commit printed by the updater. [Older installations, worker restart and when to replace the ZIP](SETUP.md#update-an-existing-installation).

For a new installation, start with the [prerequisites](SETUP.md#mac-setup-and-recovery) and check your Mac before installing anything.

```bash
git clone --branch feature/mcp-federation https://github.com/XoxRumbleLorexoX/LGMS-Autonomous-Music-Studio.git
cd LGMS-Autonomous-Music-Studio
bash check-mac.sh
```

Run `bash install-macos.sh` for the Python studio. For GarageBand providers, follow the [reviewed build instructions](SETUP.md#installation). After a successful build, [connect the generated ZIP](SETUP.md#chatgpt-desktop) in a compatible local client.

> Call `studio_health` once with `check_permissions=true` and `inventory=true`. Report the queue, provider availability, disabled routes and missing permissions. Make no changes.

[Only seeing Allow once?](SETUP.md#when-chatgpt-offers-only-allow-once)

## What has been verified?

**43** tested in the documented Linux scope · **27** partial · **39** awaiting Mac tests · **1** pending

The [capability ledger](FEATURES.md) lists the evidence for each item. Before inviting a listener, [check the saved session and matched levels](SETUP.md#evidence-for-real-listening-and-project-sessions) with `acceptance_preflight`. The [acceptance benchmark](ONE_PASS_GOAL.md) requires real projects and independent votes. Fully autonomous creative production remains a development goal.

## Privacy and control

- Keep recordings, projects, credentials and the generated plugin ZIP private. Tool responses may include paths and track names.
- Route GarageBand operations through `studio.py` so the working-copy checks apply. Keep the original project closed.
- The [background worker](SETUP.md#unattended-local-audio-reviews) starts on request or by [explicit login opt-in](SETUP.md#optional-start-at-login). The [emergency stop](docs/export-recovery.md#emergency-stop) covers the queue and checks multi-stage GarageBand passes between commands. An in-flight command can finish.
- The local engine requires no paid model API or public server. Bundled projects retain their [upstream licences](vendor/README.md).

[Diagnostics](SETUP.md#diagnostics) · [Plugin name already exists](SETUP.md#plugin-name-already-exists) · [Repair a rejected ZIP](SETUP.md#repair-a-rejected-zip) · [Release checks](PRODUCTION_GOAL.md) · [Acceptance evidence](SETUP.md#evidence-for-real-listening-and-project-sessions)
