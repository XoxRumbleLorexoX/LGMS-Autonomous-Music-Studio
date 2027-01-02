# Try a swing arrangement

Use an authorised, saved block-chord region in a fixed-tempo 4/4 project. Start with a disposable copy. For a separate MIDI alternative, try this request.

> Run region_arrangement on region 1 of the verified Edit.band in C major with feel="compare_swing". Keep both MIDI versions separate. Give me the blind player first and wait for my choice.

Use your region number and key. The key sets MIDI metadata. Chord recognition comes from sustained notes on each beat. The guide uses synthetic sounds. It cannot establish how GarageBand patches will sound in the actual mix.

| Feel | Result |
| --- | --- |
| swing | A separate MIDI sketch with a two-to-one eighth-note rhythm |
| compare_swing | Sparse and swing MIDI sketches with a randomised, loudness-matched guide comparison |
| learn_swing | The preferred version for this style, falling back to sparse when the evidence is insufficient |

Offbeats land two thirds of a beat after the downbeat. Bass follows the lowest chord tone and can approach the next bass note using another tone from the current chord. An existing low part suppresses added bass. Unrecognised beats stay empty. The drum pattern varies on alternate bars and adds a triplet snare fill on the last beat of each four-bar phrase when supported.

Record only an actual listener response with `blind_choice`. Inspect `arrangement_preferences(alternative="swing")` to see the sparse versus swing results. These are separate from sparse versus driving. A recommendation needs at least three votes for a version and 75% agreement among up to 12 recent distinct verified comparisons for the style. Ties and neither count in the denominator.

For a prepared project with empty LGMS slots, use `arrangement_preflight` before `arrangement_copy` with `feel="swing"`. Verify the saved notes with `verify_arrangement_copy`. The offline writer works on a fresh copy. The experimental `project_arrangement_pass` also accepts swing for an explicit GarageBand test. The comparison and learning modes are for separate MIDI sketches only. Live GarageBand playback remains unverified.

## Repeated arpeggios

Start with a saved MIDI region in a disposable fixed-tempo 4/4 project. Ask LGMS to run `region_arrangement` with `allow_arpeggios=true` and show the `arpeggios` list. Each entry gives the inferred chord, zero-based start beat, start time in seconds, beat count and spacing in ticks. Compare it with the music before using the same option for an editable copy. The default remains off because a melody can outline a chord by coincidence.

LGMS looks for a four-note pitch-class pattern played twice on one channel. Eighth notes must start on a bar boundary and sixteenths on a half-bar boundary. Notes must be separate, last at least half a subdivision and start within 10% of the grid. The whole figure must fit its window and imply exactly one supported chord. Existing sustained chord decisions take priority. Irregular runs, overlapping notes and ambiguous figures do not trigger inference.

The option also applies to the editable preflight, copy and project arrangement pass. For `project_production_pass`, supply an arrangement key. The swing setting changes the generated accompaniment, not the input detection grid. Verification uses synthetic project fixtures. Live GarageBand playback remains unverified.
