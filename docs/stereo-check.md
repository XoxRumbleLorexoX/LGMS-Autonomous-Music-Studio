# Check a stereo master before keeping it

Ask LGMS to run `audition` on a local stereo WAV or AIFF. In the trial findings, look for a time range and one of these warnings.

| Warning | What to listen for |
| --- | --- |
| Stereo side reversal | An instrument appears on the opposite side. Compare the left and right channels separately. |
| Stereo narrowing | A wide passage loses separation. |
| Stereo widening | A centred sound spreads out unexpectedly. |
| Stereo balance shift | One side becomes louder relative to the other. |

The mastering comparison uses aligned 24-bit renders. A level change should preserve the stereo image. LGMS compares the sum and difference of the two channels over roughly 25 ms at a time. It compensates for overall gain and ignores faint windows and windows without a stable shared centre. A finding holds the trial for listening and retains the premaster. The original project and recordings remain unchanged.

The check flags a reversal when the side signals correlate below −0.9 and both carry more than −24 dB of the stereo power. A change over 9 dB in side energy share is flagged when the stronger share exceeds −20 dB. A shift over 4 dB in right-to-left balance is also flagged. The report shows the first window’s values for each flagged interval. A long event can span several processing blocks.

These are conservative checks for level-only mastering. They can miss very short changes and quiet details. Intentional panning, widening and arrangement edits need a separate listening comparison. Standalone `release_check` runs its own file and loudness checks. It does not run this mastering comparison.

## Direct masters

For a local bounce, try asking LGMS to run `master_bounce` on Mix.aiff with destination Mix-master.wav and a target of −16 LUFS. For a verified open GarageBand editing copy, use `export_master` with a unique request ID. Both paths use the same mastering comparison as `audition`.

Read `decision` in the result, or `master.decision` for a GarageBand export.

| Decision | What you receive |
| --- | --- |
| mastered | A separate 24-bit WAV of the selected candidate, checked again for loudness and true peak. |
| unchanged | A separate WAV matching the decoded premaster. It met the limits and had no other warnings. |
| held | The requested output is unused and the output path and checksum are null. Inspect the reasons before another attempt. |

The review folder sits under a new private LGMS-Master directory beside the destination. It contains the premaster, trial audio, Review.json and listening previews matched within 0.2 LU. Compare A.wav with B.wav at the same playback volume. If there was a second attempt, the first pair is EarlierA.wav and EarlierB.wav. A technical pass never establishes listening preference or release approval.

## Personal mastering preferences

Use this workflow for your own listening decisions. A preference does not certify a release or count as a panel of independent listeners.

1. Set your local style with `save_preference`. A production job uses its saved style. A standalone review or direct GarageBand master uses the current style when the comparison is created.
2. Run `mastering_comparison` with a completed `job` or the `export_request_id` used for `export_master`. Specify attempt 1 or 2. Open the local Listen.html player and switch between the randomised, matched previews. Only record your actual response with `blind_choice`. Ties and neither are valid.
3. Ask for `mastering_preferences` with processor `linked peaks` or `loudnorm`. LGMS replays the comparisons and checks their receipts. Keep the source, review, player and previews in place. Earlier votes without mastering metadata do not contribute.
4. To apply the result, request `learn_mastering=true` on `master_bounce` or `export_master`. The default is off. Queued jobs keep their existing technical decision rules.

Only technically selected dynamics renders contribute. Corrected loudnorm is grouped with loudnorm. Gain-only changes and failed technical trials are excluded. LGMS counts up to 12 recent distinct comparisons per processor and style. Repeat inputs and repeated decoded audio are skipped. A recommendation requires at least three votes for one version and at least 75% of all counted responses, including ties and neither.

When the premaster wins, a technically acceptable render from that processor stays in the review folder for listening. The result has `decision="held"` and `personal_hold=true`. Review.json keeps the technical selection and records the preference evidence separately. A preference for the render never overrides a failed technical check.
