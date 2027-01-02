# Review MIDI timing

Use a saved working copy from `snapshot`. The tool reads a single MIDI region and verifies the session and working fingerprint before and after the review. It does not move notes. The automatic arrangement scan also returns a timing review under each readable region in `arrangement.scanned`, even when no supported chord is found.

> Run region_timing_review on the verified Edit.band, region 2, using the triplet grid. Give me the three biggest departures from this player's usual timing. Include the channel and time inside the region.

## Read the results

- Region numbers and MIDI channels start at one. Times start at the beginning of the saved region. Add the region's placement time to find the position in the song.
- A difference of −35 ms means the onset is 35 ms earlier than the median for the same channel and subdivision. Listen to the surrounding beats before deciding whether to change anything.
- The report counts all flags and lists up to 20 by absolute deviation. Insufficient repeated timing means no comparable pattern was available. No outliers applies only to the onsets compared.

## What the tool measures

LGMS uses 960 ticks per quarter note at a constant whole-number tempo from 20 to 300 BPM. The default grid uses 240 ticks. For eighth-note triplets use 320 ticks. The project arrangement scan uses the default. Rerun the individual tool for triplets.

Simultaneous notes count once per channel. Several different onset times in the same grid slot are excluded to avoid interpreting rolls as mistakes. Each comparison needs six occupied slots at the same subdivision across beats. LGMS skips groups where the absolute median offset plus three median absolute deviations reaches 40% of the spacing.

A flag requires at least 25 ms, 12% of the spacing and five median absolute deviations. High severity means at least 50 ms. High confidence means at least 12 observations with median absolute deviation at most 6 ms. These are heuristics for audition priority. They do not establish whether a performance is good or bad. Different instruments sharing a channel, style changes and events crossing grid boundaries can mislead the comparison.

Tested on synthetic MIDI fixtures. Live GarageBand timing and human listening results remain unverified.

## Audition a timing alternative

> Use region_timing_alternative on MIDI region 1 of my verified working copy. Use the sixteenth grid and 50 percent strength. Give me the two MIDI files, the locations of moved notes and the reasons for any skipped changes.

LGMS looks at the 20 largest reported deviations on one MIDI channel. Only high-confidence findings qualify. An onset moves towards its usual position by the selected percentage (an integer from 1 to 100, default 50). For example, a note 40 ms behind the usual feel moves 20 ms earlier at 50%. Chords move together. LGMS leaves a group in place if its movement would cross a region boundary or touch an overlapping performance. Invalid same-pitch overlaps in the input block export. No eligible changes means no files are written.

The new session subfolder contains three files.

- `Original.mid` is a note-only export from the saved working region.
- `Alternative.mid` has the same note pitches, channel, velocities, durations and region length with selected start times shifted. Both files use 960 ticks per quarter note. LGMS reads back the tempo, note events and end tick before returning the pair.
- `Timing.json` records the before and after timing assessments, shifts, holds, file hashes and source identity.

To compare, use two tracks with the same instrument and settings on a disposable duplicate. Align both files at the original region start, mute the existing region and audition one track at a time. Keep the project tempo. The exports omit pedal, expression, automation, instrument selection and effects. The timing report measures consistency only. Keep the original performance if it feels better. No automatic import or GarageBand playback takes place.
