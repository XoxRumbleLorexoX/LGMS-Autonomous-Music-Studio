# Recover a direct GarageBand export

Use a fresh request ID for each intentional export. Keep the same Mac user, audio root and local queue database throughout. The three tools share an ID namespace. Older calls without an ID have no retry protection.

> Run project_audition on the closed disposable project Trial.band with request_id trial-2027-01-a. If the response is lost, check export_request_status with that same ID. Do not start another export.

A successful first call returns the usual production result. Repeating the same arguments and ID returns the receipt. Changing the arguments with that ID is rejected. If two calls start together, one may report a busy writer or an existing request. Check status after the first finishes.

| Status | What to do |
| --- | --- |
| found is false | Check the original installation and ID. A missing record cannot prove nothing ran. |
| dispatch_pending | The working copy was recorded before dispatch. Inspect the active document and export folder. The command may still be running or have finished without a checkpoint. |
| bounce_saved | The AIFF was hashed. Wait for processing or inspect the saved bounce before running any separate offline recovery. |
| review_saved | The matched review was saved before the production analysis. Check the listed Review.json and A/B files. |
| audio_saved | The production delivery was saved before the final stage. The optional arrangement may still be running or may have failed. |
| held | The master was withheld. Inspect Review.json and listen to A.wav and B.wav. Retrying with the same ID returns status only. |
| finished | Check completed and evidence_intact. Read the review and compare the audio before accepting a candidate. |

The status tool checks the saved session identity and SHA-256 of each listed file. A later edit, moved file or changed backup can invalidate evidence. The receipt covers the bounce and the listed master or review files, plus the production manifest, HTML report and retained audio where applicable. New receipts also check all files in the delivery inventory, the arrangement record and both MIDI alternatives when generated. Earlier receipts retain their original coverage. The checks exclude synthetic sketch listening sessions, unsaved GarageBand state, audio quality and listener preference. It never opens GarageBand or resumes interrupted work.

## Verify audio independently of the project

For a direct production at audio_saved or finished, ask LGMS to run `verify_delivery` with `export_request_id` set to the original request ID. If the delivery moved, also supply `folder` pointing to the directory containing Production.json under the same audio root. Keep the original local queue database. The tool checks the archived files against the manifest hash saved by the export and returns `export_hash_checked`. It cannot restore or validate the original GarageBand session or separate MIDI sketches from this folder alone.

Use project_pass_status for mixer and arrangement passes and submission_status for queued audio jobs.
