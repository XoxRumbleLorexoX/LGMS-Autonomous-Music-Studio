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
