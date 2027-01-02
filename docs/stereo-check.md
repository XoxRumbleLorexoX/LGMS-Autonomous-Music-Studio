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

1. Set your local style with `save_preference`. A production job uses its saved style. Direct project reviews use their saved processing style when available. Other standalone reviews use the current style when the comparison is created.
2. Run `mastering_comparison` with a completed `job` or the `export_request_id` used for `export_master`, `project_audition` or `project_production_pass`. Specify attempt 1 or 2. Open the local Listen.html player and switch between the randomised, matched previews. Only record your actual response with `blind_choice`. Ties and neither are valid.
3. Ask for `mastering_preferences` with processor `linked peaks` or `loudnorm`. LGMS replays the comparisons and checks their receipts. Keep the source, review, player and previews in place. Earlier votes without mastering metadata do not contribute.
4. To apply the result, request `learn_mastering=true` on `master_bounce`, `export_master`, `production_pass` or `enqueue_production`. The default is off. The simpler `enqueue_review` path always uses the technical decision.

Only dynamics renders that passed the technical checks contribute. A render held solely because of earlier listening choices can still be reconsidered in a new blind comparison. Corrected loudnorm is grouped with loudnorm. Gain-only changes and failed technical trials are excluded. LGMS counts up to 12 recent distinct comparisons per processor and style. Repeat inputs and repeated decoded audio are skipped. A recommendation requires at least three votes for one version and at least 75% of all counted responses, including ties and neither.

When the premaster wins, a technically acceptable render from that processor stays in the review folder for listening. Direct masters report `decision="held"` and `personal_hold=true`. Review.json keeps the technical selection and records the preference evidence separately. For production passes a personal hold selects Premaster.wav, marks the trial as technically passed but withheld and sets review status. Further mix and revision checks may retain an earlier version. Check `retained` to find the actual audio. A preference for the render never overrides a failed technical check.

### Unattended example

> Queue Mix.wav with enqueue_production, learn_mastering=true and request_id mix-01. When complete, read review_result and show me the retained audio, matched previews, and any personal hold.

The submission saves the style and replayed comparison summaries for both processors before the worker starts. Changing your preferences later leaves the submitted decision rules intact, even after interruption. An exact retry with the same request ID reuses the existing job. To apply newer preferences to the same audio, submit a new job with a fresh ID. The local report shows the vote counts for the applicable processor. Individual comments and ballot audio stay outside the report.

### GarageBand project passes

Start with a closed disposable project. Live GarageBand validation is still required. For example, ask LGMS to run `project_production_pass` on Trial.band with `learn_mastering=true` and `request_id="trial-01"`. To compare the premaster with the first attempt, request `mastering_comparison` with `export_request_id="trial-01"` and `attempt=1`. Use the ID from the original request, even if the response was lost. An intact saved review can be heard before the rest of a production finishes.

The same opt-in applies to `project_audition`, `project_mix_pass` and `project_arrangement_pass`. LGMS reads preferences before opening the working copy. For mixer and arrangement passes, use the queued job ID for mastering comparisons. A personal hold sends the edited premaster to review. The full project comparison may retain the pre-edit baseline. Check the retained path and the report before choosing a version.

A queue emergency stop blocks subsequent mixer and arrangement commands at command boundaries. A command in progress may finish. Inspect the working copy and journal before any new edit. Retrying an existing request ID only reads status.
