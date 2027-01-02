"""Local production report, with no scripts, remote assets or user paths."""

import json
import os
from html import escape
from pathlib import Path
from urllib.parse import quote

from bounce import digest
from playback import PROFILES

HEADER = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; media-src 'self' file:; base-uri 'none'">
<title>LGMS · Production review</title>
<style>
*{box-sizing:border-box}body{margin:0;background:#101421;color:#eef1fa;font:16px/1.55 system-ui,sans-serif}
main{margin:auto;max-width:960px;padding:4vw}h1{font-size:clamp(28px,5vw,48px);letter-spacing:-.04em;margin:10px 0}
h2{font-size:21px;margin:32px 0 12px}a,summary{color:#86ead3}summary{cursor:pointer}
header,article,details{background:#1a2134;border-radius:15px;padding:20px;margin:12px 0}
header{border-top:4px solid #73e6cf}small{color:#bfb4fc;letter-spacing:.1em;font-weight:bold}
p{color:#c2ccdf;margin:8px 0}strong{color:white}table{width:100%;border-collapse:collapse;font-variant-numeric:tabular-nums}
th,td{border-bottom:1px solid #35405b;text-align:right;padding:9px 4px}th{color:#c2ccdf}
th:first-child,td:first-child{text-align:left}.pair{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,300px),1fr));gap:14px}
audio{display:block;margin-top:14px;width:100%}code{overflow-wrap:anywhere}li{margin-bottom:8px}
@media(max-width:520px){table{font-size:12px}article,header,details{padding:13px}}
</style></head><body><main>"""


def _finding(event):
    when = f"{float(event['second']):.3f}" if "second" in event else ""
    if "end_second" in event:
        when += f"–{float(event['end_second']):.3f}"
    when = when + " s" if when else "Full track"
    channel = f" · channel {int(event['channel'])}" if "channel" in event else ""
    delta = f" · {float(event['delta_db']):+.2f} dB" if "delta_db" in event else ""
    if "side_correlation" in event:
        delta += (f" · side correlation {float(event['side_correlation']):+.2f}"
                  f" · side energy share {float(event['side_share_change_db']):+.2f} dB"
                  f" · right/left balance {float(event['balance_change_db']):+.2f} dB")
    return f"{when}{channel} · {escape(event['issue'])}{delta}"


def _run_details(run):
    lines = ["<details><summary>" + escape(run["decision"]) + "</summary>"]
    if room := run.get("room"):
        lines.append(
            f"<p>Room return · track {int(room['return_track'])} · {escape(room['selected'])} · {escape(room['reason'])}</p>"
        )
    if run["legacy"]:
        lines.append("<p>Earlier log format. Some measurements are unavailable.</p>")
    if run["recovered"]:
        lines.append("<p>Resumed from the saved master.</p>")
    for reason in run["reasons"]:
        lines.append("<p>" + escape(reason) + "</p>")
    for check in run["comparisons"]:
        a, b = check["preview_lufs"]
        lines.append(
            f"<p>{escape(check['stage'].capitalize())} · previews {float(a):.2f} and {float(b):.2f} LUFS · {int(check['event_count'])} findings</p>"
        )
        if check["preview_b"] == "retained mix":
            lines.append(
                "<p>Findings describe the rejected proposal. Preview B plays the retained mix.</p>"
            )
        for event in check["first_events"]:
            lines.append("<p>" + _finding(event) + "</p>")
    for index, trial in enumerate(run["mastering"], 1):
        result = (
            "selected at mastering" if trial.get("promote") else "held at mastering"
        )
        lines.append(f"<p>Trial {index} · {escape(trial['method'])} · {result}</p>")
        if measured := trial.get("measured"):
            lines.append(
                f"<p>{float(measured['lufs']):.2f} LUFS · {float(measured['dbtp']):.2f} dBTP · {float(measured['lra']):.2f} LU range</p>"
            )
        for reason in trial.get("reasons", []):
            if reason not in run["reasons"]:
                lines.append("<p>" + escape(reason) + "</p>")
    lines.append(
        "<p>Mastering stopped · " + escape(run["mastering_stop"]) + "</p></details>"
    )
    return "".join(lines)


def write_report(folder, production, review):
    review_dir = Path(production["review"]["folder"])
    selected = Path(production["selected"])
    retained = Path(production["retained"])
    whole = production.get("whole_mix")
    comparison = folder / "OriginalComparison" if whole else review_dir
    mixer = production.get("mixer")
    arrangement = production.get("arrangement")
    baseline = comparison / ("Baseline.wav" if mixer or arrangement else "Dry.wav")
    original = (
        "Pre-edit GarageBand bounce"
        if mixer or arrangement
        else "Original stem balance"
    )
    previews = (whole or review)["previews"]
    if (
        selected != review_dir / review["selected_file"]
        or digest(selected) != review["selected_sha256"]
    ):
        raise ValueError("Selected audio changed before delivery")
    guard = production.get("revision_check")
    local = retained
    if guard:
        from revision_guard import verify_guard

        verify_guard(folder, production)
        local = Path(guard["local_mix"])
    if local != selected and (
        not whole or local != baseline or digest(local) != whole["source_sha256"]
    ):
        raise ValueError("Unverified fallback")

    def uri(path):
        return quote(os.path.relpath(path, folder), safe="/")

    def link(path, text):
        return f'<a href="{uri(path)}">{escape(text)}</a>'

    status = production["technical_status"]
    lines = [
        HEADER,
        "<header><small>LGMS &nbsp; / &nbsp; PRODUCTION REVIEW</small>",
        f"<h1>Technical result · {escape(status)}</h1>",
        f"<p>Retained for listening &nbsp; {link(retained, retained.name)}</p>",
        "<p>Listen before release. No listener approval or publication is implied.</p>",
    ]
    if revision := production.get("preferences", {}).get(
        "vocal_revision"
    ) or production.get("preferences", {}).get("transition_revision"):
        lines.append(
            f"<p>Listener-selected {escape(revision['edit'])} alternative · parent job {escape(revision['parent_job'])} · blind trial {escape(revision['trial'])} · choice {escape(revision['choice'])}. The original mix remains available.</p>"
        )
    if room := production.get("room"):
        lines.append(f"<h3>Room return · {escape(room['selected'])}</h3>")
        lines.append(
            f"<p>{escape(room['reason'])}. Track {int(room['return_track'])} · {float(room['settings']['return_db']):g} dB · {len(room['trial_ids'])} personal comparisons counted.</p>"
        )
        for reason in room["reasons"]:
            lines.append("<p>" + escape(reason) + "</p>")
        for key in sorted(room["hashes"]):
            lines.append(
                "<p>"
                + link(folder / "Room" / (key + ".wav"), "Backup · " + key)
                + "</p>"
            )
        if levels := room.get("previews"):
            lines.append(
                "<p>Before mastering · "
                + " · ".join(
                    link(
                        folder / "Room" / (label + ".wav"),
                        f"{title} {levels[label]['lufs']:.2f} LUFS",
                    )
                    for label, title in (("A", "Dry"), ("B", "Room"))
                )
                + "</p>"
            )
    vocal_policy = production.get("preferences", {}).get("vocal_policy", {})
    if transition := production.get("preferences", {}).get("transition_revision"):
        lines.append("<h3>Listener-selected automation</h3><ul>")
        for edit in transition["automation"]:
            lines.append(
                f"<li>{escape(transition['track'])} at {edit['at_s']:.3f} s · maximum cut {edit['maximum_cut_db']:.2f} dB · level difference {edit['before_db']:+.2f} to {edit['after_db']:+.2f} dB</li>"
            )
        lines.append("</ul>")
    if vocal_policy.get("requested") == "learn":
        counted = len(vocal_policy["trial_ids"])
        reason = (
            "Personal recommendation"
            if vocal_policy.get("recommendation")
            else "Default used because no preference met the threshold"
        )
        lines.append(
            f"<h3>Vocal treatment · {escape(vocal_policy['mode'])}</h3><p>{reason}. Comparisons counted at submission · {counted}.</p>"
        )
        if "unverified" in vocal_policy:
            lines.append(
                f"<p>Skipped · {int(vocal_policy['unverified'])} unverified and {int(vocal_policy['repeated'])} repeated. Counted without an original decision checksum · {int(vocal_policy['legacy_unpinned'])}.</p>"
            )
    if policy := production.get("preferences", {}).get("balance_policy"):
        lines.append(
            f"<p>Personal balance setting · {len(policy['trial_ids'])} verified comparisons · section dips capped at {float(policy['maximum_cut_db']):g} dB. Listening is still required.</p>"
        )
    if stem_origin := production.get("preferences", {}).get("stem_revision"):
        holds = stem_origin["prior_holds"] + 1 if guard["keep_parent"] else 0
        lines.append(
            f"<p>Stem controls from job {escape(stem_origin['base_job'])} · consecutive technical holds {holds} of 2.</p>"
        )
        if advice := stem_origin.get("balance_review"):
            lead, bed = advice["tracks"]
            lines.append(
                f"<p>Presence-band trial · lead {int(lead)}, backing {int(bed)}. "
                f"Sustained competing windows before and after the trial trim "
                f"{int(advice['competing_windows'])} → {int(advice['trial_competing_windows'])} "
                f"of {int(advice['windows'])}. Listen to assess clarity.</p>"
            )
            if ranking := advice.get("ranking"):
                lines.append(
                    "<h3>Backing priority</h3><p>Proposed cut depth times duration, in dB·s. Higher scores go first.</p><ol>"
                )
                for entry in ranking:
                    lines.append(
                        f"<li>Track {int(entry['backing'])} · {float(entry['db_seconds']):.2f} dB·s · {escape(entry['reason'])}</li>"
                    )
                lines.append("</ol>")
            if sections := advice.get("sections"):
                lines.append(
                    "<h3>Backing automation</h3><p>Median backing level relative to the lead in its strongest presence band, before common output trim.</p><ul>"
                )
                for section in sections:
                    lines.append(
                        f"<li>{float(section['start_s']):.3f}–{float(section['end_s']):.3f} s · "
                        f"cut {float(section['cut_db']):.2f} dB · "
                        f"gap {float(section['before_db']):+.2f} → {float(section['after_db']):+.2f} dB</li>"
                    )
                lines.append("</ul>")
        if holds >= 2:
            lines.append(
                "<p>Revision chain stopped. Review the retained balance before making further changes.</p>"
            )
    if production.get("recovered_from_master"):
        lines.append(
            "<p>Delivery resumed from the verified mastering checkpoint. The interrupted output folder is preserved.</p>"
        )
    if guard:
        root = folder / "Revision"
        message = (
            "Previous mix retained. The revision is held for listening."
            if guard["keep_parent"]
            else "Revision cleared the technical checks. Listen before deciding."
        )
        stage = (
            "transition"
            if production.get("preferences", {}).get("transition_revision")
            else "stem"
            if production.get("preferences", {}).get("stem_revision")
            else "vocal"
        )
        lines.append(
            f"<h2>Previous mix and {stage} revision</h2><p>"
            + message
            + "</p><p>"
            + link(root / "A.wav", "A · Previous mix")
            + " · "
            + link(root / "B.wav", "B · Revised mix")
            + " · Matched within 0.2 LU</p>"
        )
        if (
            production["preferences"].get("stem_revision")
            or production["preferences"].get("transition_revision")
            or production["preferences"].get("vocal_revision", {})
        ).get("parent_premaster_sha256"):
            lines.append(
                "<p>"
                + link(root / "ParentPremaster.wav", "Previous premaster")
                + " · "
                + link(review_dir / "Premaster.wav", "Trial premaster")
                + (
                    " · Previous premaster retained."
                    if guard["keep_parent"]
                    else " · Trial premaster retained."
                )
                + "</p>"
            )
        if chain := guard.get("chain_comparison"):
            lines.append(
                "<h3>Starting mix and retained mix</h3><p>"
                + link(root / "ChainA.wav", "A · Starting mix")
                + " · "
                + link(root / "ChainB.wav", "B · Retained mix")
                + " · Matched within 0.2 LU</p>"
            )
            lines.append(
                f"<p>Proposed revision compared with the starting mix · {int(chain['event_count'])} local changes flagged.</p>"
            )
            if guard["keep_parent"] and chain["events"]:
                lines.append(
                    "<p>These findings refer to the rejected proposal. The starting pair above plays the retained mix. Hear the proposal in the previous-mix comparison.</p>"
                )
            for event in chain["events"]:
                lines.append(f"<p>{_finding(event)}</p>")
        for reason in guard["reasons"]:
            lines.append("<p>" + escape(reason) + "</p>")
        for event in guard["comparison"]["events"]:
            lines.append(f"<p>{_finding(event)}</p>")
    elif retained != selected:
        lines.append(
            f"<p>The full mix needs review. The {original.lower()} is retained while the processed version remains available for comparison.</p>"
        )
    elif selected.name == "Premaster.wav":
        lines.append("<p>The mastering trial did not replace the premaster.</p>")
    lines.append("</header><h2>Matched listening comparison</h2>")
    gap = abs(previews["A"]["lufs"] - previews["B"]["lufs"])
    if not gap <= 0.2:
        raise ValueError("Unmatched report previews")
    lines.append(
        f'<p>Difference {gap:.2f} LU. Keep playback volume fixed. These labels are visible.</p><div class="pair">'
    )
    labels = (
        (original, "Selected render") if whole else ("Premaster", "Mastering trial")
    )
    for label, title in zip(("A", "B"), labels):
        path = comparison / (label + ".wav")
        if digest(path) != previews[label]["sha256"]:
            raise ValueError("Listening preview changed before delivery")
        lines.append(
            f'<article><small>{label} &nbsp; {previews[label]["lufs"]:.2f} LUFS</small><p>{link(path, title)}</p><audio controls preload="none" src="{uri(path)}"></audio></article>'
        )
    lines.append("</div>")
    if clips := production.get("listening_cues"):
        lines.append(
            "<h2>Hear flagged changes</h2><p>These labelled excerpts preserve the gain of the full previews, matched within 0.2 LU. Short passages can differ in loudness. Keep the volume fixed.</p>"
        )
        for clip in clips:
            event = clip["event"]
            lines.append(
                f"<article><strong>{_finding(event)}</strong><p>Listen at {clip['cue_frame'] / clip['rate']:.3f} s in this excerpt.</p>"
            )
            for mode in ("", "Mono"):
                if mode + "A" not in clip["files"]:
                    continue
                if mode:
                    lines.append("<p>Mono check · equal left and right average</p>")
                lines.append('<div class="pair">')
                for side in "AB":
                    path = folder / clip["files"][mode + side]
                    label = side + " · " + clip["labels"][side]
                    lines.append(
                        f'<div><p>{link(path, label)}</p><audio controls preload="none" src="{uri(path)}"></audio></div>'
                    )
                lines.append("</div>")
            lines.append("</article>")
    if ref := production.get("reference_comparison"):
        lines.append("<h2>Local reference comparison</h2>")
        if ref["status"] == "matched":
            levels = ref["previews"]
            delta = abs(levels["A"]["lufs"] - levels["B"]["lufs"])
            lines.append(
                f'<p>Integrated difference {delta:.2f} LU. Different songs can have different lengths and momentary levels. These labelled previews are excluded from blind votes.</p><div class="pair">'
            )
            for label, title in (("A", "Retained audio"), ("B", "Your reference")):
                path = folder / "ReferenceComparison" / (label + ".wav")
                if digest(path) != levels[label]["sha256"]:
                    raise ValueError("Reference preview changed before delivery")
                lines.append(
                    f'<article><small>{levels[label]["lufs"]:.2f} LUFS</small><p>{link(path, title)}</p><audio controls preload="none" src="{uri(path)}"></audio></article>'
                )
            lines.append("</div>")
        else:
            lines.append(
                "<p>No measurable reference loudness. Matched previews unavailable.</p>"
            )
        if production["reference_delta_db"]:
            lines.append(
                "<p>Relative band power before mastering versus reference. Positive values indicate a larger share of energy in the mix. Use these differences as listening cues.</p><ul>"
            )
            for key, value in production["reference_delta_db"].items():
                lines.append(
                    f"<li>{escape(key.replace('_', ' '))} · {value:+.2f} dB</li>"
                )
            lines.append("</ul>")
    lines.append("<h2>Delivery measurements</h2>")
    lines.append(
        f"<p>Requested target {review['target_lufs']:.1f} LUFS · ceiling {review['ceiling_dbtp']:.1f} dBTP</p>"
    )
    lines.append(
        "<table><tr><th>Version</th><th>LUFS</th><th>dBTP</th><th>LRA (LU)</th></tr>"
    )
    versions = []
    if guard:
        versions.append(
            (folder / "Revision" / "Parent.wav", guard["comparison"]["source"])
        )
    if whole:
        versions.append((baseline, whole["source"]))
    versions.extend(
        [
            (review_dir / "Premaster.wav", review["source"]),
            (review_dir / "Candidate.wav", review["candidate"]),
        ]
    )
    if review.get("earlier_previews"):
        versions.insert(
            -1, (review_dir / "Earlier.wav", review["trials"][0]["measured"])
        )
    for path, stats in versions:
        lines.append(
            f"<tr><td>{link(path, path.name)}</td><td>{stats['lufs']:.2f}</td><td>{stats['dbtp']:.2f}</td><td>{stats['lra']:.1f}</td></tr>"
        )
    lines.append("</table><h2>Production decisions</h2>")
    if "project_identity" in production:
        package = (
            "Backup.band"
            if Path(production["retained"]).name == "Baseline.wav"
            else "Edit.band"
        )
        lines.append(
            f"<h3>Editable GarageBand project</h3><p>The retained audio comes from GarageBand/{package}. Both the saved edit and the original backup are included. Mastering is in the separate audio files. Use restore_delivery_project to work on a fresh copy. Playback and external plug-ins still need checking on your Mac.</p>"
        )
    if arrangement:
        lines.append(
            "<p>Experimental arrangement · "
            + escape(arrangement["feel"])
            + " · compare the two full exports before choosing a version.</p><ul>"
        )
        for slot in arrangement["slots"]:
            lines.append(
                f"<li>Track {int(slot['track'])} · {escape(slot['part'])} · {int(slot['count'])} notes</li>"
            )
        lines.append("</ul>")
    elif mixer:
        lines.append(
            "<p>GarageBand mixer values checked after reopening the working copy. These are slider positions.</p><ul>"
        )
        for before, after in zip(mixer["before"], mixer["after"], strict=True):
            if before["track"] != after["track"]:
                raise ValueError("Inconsistent mixer evidence")
            changes = ", ".join(
                f"{k} {int(before[k])} → {int(after[k])}"
                for k in ("volume", "pan")
                if k in before
            )
            lines.append(f"<li>Track {int(before['track'])} · {changes}</li>")
        lines.append("</ul>")
    elif whole:
        vocal = production["vocal"]
        cut = production["deess"].get("applied_peak_cut_db", 0)
        lines.append(
            f"<p>Maximum de-essing cut {cut:.2f} dB · maximum backing reduction {vocal['maximum_backing_reduction_db']:.2f} dB · common stem gain {vocal['bus_gain_db']:.2f} dB.</p>"
        )
        if replay := production.get("vocal_replay"):
            errors = replay["maximum_sample_error"]
            lines.append(
                f"<h3>Vocal render verification</h3><p>Rebuilt the proposed mix from the input backups and compared all {int(replay['frames']):,} frames per channel. Maximum absolute sample error relative to full scale</p><ul>"
            )
            for name in ("Lead.wav", "Backing.wav", "VocalMix.wav"):
                lines.append(f"<li>{name} · {errors[name]:.3g}</li>")
            lines.append(
                "</ul><p>This checks reproducibility. Follow the retained version above for the listening decision.</p>"
            )
        ess = production["deess"]
        if "near_body_threshold_db" in ess:
            lines.append(
                f"<p>De-essing threshold near vocal activity {ess['near_body_threshold_db']:.1f} dBFS. Elsewhere {ess['threshold_db']:.1f} dBFS.</p>"
            )
            if "trial_high_reduction_db" in ess:
                body = ess["trial_body_delta_db"]
                change = (
                    "below measurement floor" if body is None else f"{body:+.2f} dB"
                )
                lines.append(
                    f"<p>De-essing trial during active intervals · high-band reduction {ess['trial_high_reduction_db']:.2f} dB · vocal body change {change}.</p>"
                )
            if ess.get("bypass_reason"):
                lines.append(f"<p>Trial bypassed · {escape(ess['bypass_reason'])}.</p>")
        if vocal.get("processor") == "selective":
            lines.append(
                "<h3>Vocal space</h3><p>The vocal controls the backing in four bands. Times show the first three reductions of at least 0.5 dB per band.</p>"
            )
            if not vocal["maximum_backing_reduction_db"]:
                lines.append(
                    "<p>No qualifying overlap. The backing EQ stayed unchanged.</p>"
                )
            else:
                lines.append(
                    "<table><tr><th>Band (Hz)</th><th>Peak cut</th><th>Events</th><th>First intervals (s)</th></tr>"
                )
                for band in vocal["bands"]:
                    lo, hi = band["band_hz"]
                    times = ", ".join(
                        f"{start:.2f}–{end:.2f}"
                        for start, end in band["first_events"][:3]
                    )
                    lines.append(
                        f"<tr><td>{int(lo)}–{int(hi)}</td><td>{band['peak_cut_db']:.2f} dB</td><td>{int(band['event_count'])}</td><td>{times or '—'}</td></tr>"
                    )
                lines.append("</table>")
        lines.append(
            "<p>Sum the two stems at unity to reconstruct the processed mix before mastering.</p>"
        )
        lines.append(
            " · ".join(
                link(folder / name, name)
                for name in ("Lead.wav", "Backing.wav", "VocalMix.wav")
            )
        )
    if bundle := production.get("stem_bundle"):
        prior = (
            production.get("preferences", {})
            .get("stem_revision", {})
            .get("parent_bundle")
        )
        held = prior and guard["keep_parent"]
        active = folder / "Revision" / "Editable" if held else folder / "Editable"
        tracks = prior["tracks"] if held else bundle["tracks"]
        lines.append(
            "<h3>Editable stem mix</h3><p>"
            + link(
                active / "MixSession.json",
                "Open the retained LGMS session" if prior else "Open the LGMS session",
            )
            + f" · {len(tracks)} aligned tracks. Use mix_stems to render a new version. The controls reproduce the input before mastering.</p>"
        )
        lines.append(
            "<p>"
            + " · ".join(link(active / name, name) for name in sorted(tracks))
            + "</p>"
        )
        if prior:
            alternate = (
                folder / "Editable" if held else folder / "Revision" / "Editable"
            )
            lines.append(
                "<p>"
                + link(
                    alternate / "MixSession.json",
                    "Inspect the held edit" if held else "Open the previous balance",
                )
                + "</p>"
            )
    if transition and transition.get("parent_bundle"):
        prior = folder / "Revision" / "Editable" / "MixSession.json"
        proposed = (
            folder / "OriginalComparison" / "Editable" / "MixSession.json"
            if production.get("dry_bundle")
            else folder / "MixSession.json"
        )
        lines.append(
            "<h3>Backing revision sessions</h3><p>"
            + link(prior, "Previous balance")
            + " · "
            + link(proposed, "Proposed balance")
            + "</p>"
        )
    if production.get("preferences", {}).get("vocal_revision", {}).get("parent_bundle"):
        prior = folder / "Revision" / "Editable" / "MixSession.json"
        lines.append(
            "<h3>Vocal revision sessions</h3><p>"
            + link(
                prior,
                "Open the retained vocal balance"
                if guard["keep_parent"]
                else "Open the previous vocal balance",
            )
            + " · "
            + link(
                folder / "MixSession.json",
                "Inspect the held vocal edit"
                if guard["keep_parent"]
                else "Open the retained vocal edit",
            )
            + "</p>"
        )
    if production.get("dry_bundle"):
        lines.append(
            "<h3>Retained dry balance</h3><p>"
            + link(
                folder / "OriginalComparison" / "Editable" / "MixSession.json",
                "Open the retained dry session",
            )
            + " · Track 1 is the original backing and track 2 is the original lead. The retained dry WAV is the unmastered mix.</p>"
        )
    if production.get("stem_session_sha256"):
        lines.append(
            "<p>"
            + link(folder / "MixSession.json", "Editable LGMS mix")
            + " · Track 1 is the processed backing. Track 2 is the processed lead. Use mix_stems to render another balance from these stems. They reconstruct the mix before mastering, even if another version was retained.</p>"
        )
    if whole:
        for reason in whole["failures"] + whole["review"]:
            lines.append(f"<p>Full mix · {escape(reason)}</p>")
        if whole.get("events"):
            lines.append(
                f"<details><summary>Changes against baseline · {int(whole['event_count'])} findings</summary><p>Up to 100 findings from one-second and overlapping 20 ms checks after level compensation.</p><ul>"
            )
            for event in whole["events"]:
                lines.append(f"<li>{_finding(event)}</li>")
            lines.append("</ul></details>")
    if pattern := review.get("mastering_preferences"):
        votes = pattern["counts"]
        lines.append(
            "<h3>Personal mastering preferences</h3>"
            f"<p>{escape(pattern['processor'])} · {int(votes['premaster'])} premaster, "
            f"{int(votes['render'])} render, {int(votes['tie'])} tie, "
            f"{int(votes['neither'])} neither. Recorded before rendering.</p>"
        )
        if review.get("personal_hold"):
            lines.append("<p>The trial passed the technical checks. Your earlier blind choices "
                         "favoured the premaster, so LGMS kept it for the next comparison.</p>")
    for i, trial in enumerate(review["trials"], 1):
        decision = (
            "selected for mastering comparison" if trial["promote"] else "held back"
        )
        gain = trial.get("gain_db")
        adjustment = f" ({gain:+.2f} dB)" if gain is not None else ""
        lines.append(
            f"<article><strong>Trial {i} · {escape(trial['method'])}{adjustment} · {decision}</strong>"
        )
        if "maximum_reduction_db" in trial:
            lines.append(
                f"<p>Maximum linked reduction {trial['maximum_reduction_db']:.2f} dB · {100 * trial['affected_fraction']:.1f}% of audio reduced by more than 0.1 dB</p>"
            )
        if "at" in trial:
            lines.append(f"<small>{escape(trial['at'])}</small>")
        if i == 1 and review.get("earlier_previews"):
            lines.append(
                "<p>Matched first trial · "
                + link(review_dir / "EarlierA.wav", "Premaster")
                + " · "
                + link(review_dir / "EarlierB.wav", "First render")
                + "</p>"
            )
        if trial.get("events"):
            lines.append("<details><summary>Mastering findings by time</summary><ul>")
            for event in trial["events"]:
                lines.append(f"<li>{_finding(event)}</li>")
            lines.append("</ul></details>")
        for reason in trial["reasons"]:
            lines.append(f"<p>{escape(reason)}</p>")
        lines.append("</article>")
    if review.get("stop_reason"):
        lines.append("<p>Mastering stopped · " + escape(review["stop_reason"]) + "</p>")
    cues = production["diagnosis"]
    lines.append(f"<h2>Where to listen · {cues['event_count']} input findings</h2>")
    lines.append(
        "<p>Times are seconds from the start of the input. Up to 60 findings are shown. These are listening cues, not confirmed defects.</p>"
    )
    if transitions := cues.get("transition_map"):
        from structure import report_html as transition_html

        lines.append(transition_html(transitions))
        if preview := production.get("transition_preview"):
            if preview["status"] == "preview":
                root = folder / "Transition"
                lines.append(
                    "<h3>Optional level automation · "
                    + escape(preview["track"])
                    + "</h3><p>Compare the two versions at the times below. The main production is unchanged.</p><p>"
                    + link(root / "A.wav", "Original")
                    + " · "
                    + link(root / "B.wav", "Adjusted")
                    + " · "
                    + link(root / "Alternative.wav", "Full alternative")
                    + "</p><ul>"
                )
                for edit in preview["edits"]:
                    if edit.get("kind") == "repeated_passage":
                        lines.append(
                            f"<li>Softened the first passage at {edit['at_s']:.3f} s for {edit['duration_s']:.1f} s. The return at {edit['return_s']:.3f} s stays untouched. Relative level {edit['before_db']:+.2f} to {edit['after_db']:+.2f} dB.</li>"
                        )
                        continue
                    lines.append(
                        f"<li>{edit['at_s']:.3f} s · 100 ms level change {edit['before_db']:+.2f} to {edit['after_db']:+.2f} dB</li>"
                    )
                lines.append("</ul>")
            elif transitions["transition_count"] or transitions.get(
                "repeated_passages"
            ):
                lines.append(
                    "<p>No automation saved. " + escape(preview["reason"]) + ".</p>"
                )
    if harmony := cues.get("harmonic_map"):
        from harmonic_map import report_html

        lines.append(report_html(harmony))
    if performance := cues.get("vocal_review"):
        pitch = performance["pitch"]
        lines.append("<h3>Isolated lead · pitch review</h3>")
        basis = (
            "the aligned guide"
            if performance["basis"] == "guide"
            else f"the nearest equal-tempered pitch at A4 = {performance['a4_hz']:.1f} Hz"
        )
        lines.append(
            f"<p>Periodic frames {100 * performance['voiced_fraction']:.1f}% · {pitch['stable_spans']} stable spans · {pitch['flagged']} offsets of at least 25 cents. Compared with {basis}. Positive values are higher. Intentional phrasing and alternative tunings can explain offsets. The main mix keeps the original tuning.</p>"
        )
        if entries := performance.get("entries"):
            lines.append(
                f"<p>Voiced entries · {entries['paired']} unambiguous pairs from {entries['lead_entries']} lead and {entries['guide_entries']} guide entries. {entries['flagged']} differ by at least 60 ms. Positive values are later. The main mix keeps the original timing.</p>"
            )
            if entries["events"]:
                lines.append("<details><summary>Entry offsets · first 40</summary><ul>")
                for event in entries["events"]:
                    lines.append(
                        f"<li>Lead {event['lead_s']:.2f} s · guide {event['guide_s']:.2f} s · {event['offset_ms']:+d} ms</li>"
                    )
                lines.append("</ul></details>")
        if not pitch["stable_spans"]:
            lines.append(
                "<p>No sustained pitch could be evaluated reliably. Check the performance by ear.</p>"
            )
        if pitch["events"]:
            lines.append("<details><summary>Pitch offsets · first 40</summary><ul>")
            for event in pitch["events"]:
                lines.append(
                    f"<li>{event['start_s']:.2f}–{event['end_s']:.2f} s · {event['offset_cents']:+.1f} cents · periodicity {event['periodicity']:.2f}</li>"
                )
            lines.append("</ul></details>")
    if harmony := production.get("harmony_preview"):
        lines.append("<h3>Optional vocal harmony</h3>")
        if harmony["status"] == "preview":
            root = folder / "Harmony"
            lines.append(
                f"<p>{harmony['note_count']} notes · {escape(harmony['key'])} · {harmony['bpm']:g} BPM · third {escape(harmony['direction'])}. Skipped {harmony['conflicts_skipped']} possible chord conflicts. The synthetic guide is separate from the retained mix.</p>"
            )
            lines.append('<div class="pair">')
            for label, title in (
                ("A", "Backing and original lead"),
                ("B", "With synthetic harmony"),
            ):
                path = root / (label + ".wav")
                lines.append(
                    f'<article><small>{label} · {harmony["previews"][label]["lufs"]:.2f} LUFS</small><p>{link(path, title)}</p><audio controls preload="none" src="{uri(path)}"></audio></article>'
                )
            lines.append(
                "</div><p>"
                + " · ".join(
                    link(root / name, title)
                    for name, title in (
                        ("Harmony.mid", "Editable MIDI"),
                        ("Guide.wav", "Guide stem"),
                        ("Layered.wav", "Layered version"),
                        ("Harmony.json", "Note timeline"),
                    )
                )
                + "</p>"
            )
        else:
            lines.append("<p>" + escape(harmony["reason"]) + "</p>")
    if alt := production.get("pitch_preview"):
        lines.append("<h3>Optional pitch alternative</h3>")
        if alt["status"] == "preview":
            root = folder / "Pitch"
            lines.append(
                "<p>Isolated vocal only. The main mix is unchanged. Check tone, breaths and transitions before choosing this version.</p>"
            )
            lines.append(
                "<p>"
                + link(root / "Alternative.wav", "Alternative vocal stem")
                + " · "
                + link(root / "A.wav", "Original preview")
                + " · "
                + link(root / "B.wav", "Adjusted preview")
                + "</p>"
            )
            lines.append("<ul>")
            for edit in alt["edits"]:
                lines.append(
                    f"<li>{edit['start_frame'] / alt['rate']:.3f}–{edit['end_frame'] / alt['rate']:.3f} s · centre offset {edit['before_cents']:+.2f} to {edit['after_cents']:+.2f} cents</li>"
                )
            lines.append("</ul>")
        else:
            lines.append("<p>No alternative saved. " + escape(alt["reason"]) + ".</p>")
    if timing := production.get("timing_preview"):
        lines.append("<h3>Optional timing alternative</h3>")
        if timing["status"] == "preview":
            root = folder / "Timing"
            lines.append(
                "<p>Whole phrases moved on a separate vocal copy. No stretching or pitch changes. Listen against the backing before choosing.</p>"
            )
            lines.append(
                "<p>"
                + link(root / "Alternative.wav", "Alternative vocal stem")
                + " · "
                + link(root / "A.wav", "Original preview")
                + " · "
                + link(root / "B.wav", "Adjusted preview")
                + "</p><ul>"
            )
            for edit in timing["edits"]:
                lines.append(
                    f"<li>Phrase at {edit['from_frame'] / timing['rate']:.3f} s · entry offset {edit['before_ms']:+d} to {edit['after_ms']:+d} ms</li>"
                )
            lines.append("</ul>")
        else:
            lines.append(
                "<p>No alternative saved. " + escape(timing["reason"]) + ".</p>"
            )
    for kind in ("Pitch", "Timing"):
        context = production.get(kind.lower() + "_preview", {}).get("context")
        if context:
            lines.append(f"<h3>{kind} with the original backing</h3>")
            root = folder / kind / "Context"
            if context["status"] == "preview":
                lines.append(
                    "<p>Matched dry mixes · "
                    + link(root / "A.wav", "Original lead")
                    + " · "
                    + link(root / "B.wav", "Alternative lead")
                    + "</p>"
                )
            else:
                lines.append(
                    "<p>Comparison unavailable. " + escape(context["reason"]) + ".</p>"
                )
    for role, decision in production.get("polarity_previews", {}).items():
        name = (
            "Lead"
            if role == "vocal"
            else "Backing"
            if production.get("vocal")
            else "Mix"
        )
        lines.append(f"<h3>Mono compatibility · {name}</h3>")
        if decision["status"] == "preview":
            root = folder / ("Polarity-" + role)
            edit = decision["edits"][0]
            before = (
                "complete cancellation"
                if edit["original_mono_db"] is None
                else f"{edit['original_mono_db']:+.2f} dB"
            )
            lines.append(
                f"<p>Right channel inverted on a separate copy. Mono level relative to stereo changed from {before} to {edit['alternative_mono_db']:+.2f} dB. Check whether the original width was intentional.</p>"
            )
            lines.append(
                "<p>Matched stereo · "
                + link(root / "A.wav", "Original")
                + " · "
                + link(root / "B.wav", "Inverted right")
                + " · "
                + link(root / "Alternative.wav", "Full alternative")
                + "</p>"
            )
            lines.append(
                "<p>Fixed gain mono · "
                + link(root / "MonoA.wav", "Original fold-down")
                + " · "
                + link(root / "MonoB.wav", "Alternative fold-down")
                + ". Keep the same low playback volume even if A is silent.</p>"
            )
        else:
            lines.append("<p>" + escape(decision["reason"]) + "</p>")
    for role, decision in production.get("hum_previews", {}).items():
        name = (
            "Lead"
            if role == "vocal"
            else "Backing"
            if production.get("vocal")
            else "Mix"
        )
        lines.append(f"<h3>Possible mains hum · {name}</h3>")
        if decision["status"] == "preview":
            root = folder / ("Hum-" + role)
            lines.append(
                "<p>Check whether the tone belongs to the music. This edit stays separate from the mix.</p><p>"
                + link(root / "A.wav", "Original")
                + " · "
                + link(root / "B.wav", "Reduced tone")
                + " · "
                + link(root / "Alternative.wav", "Full alternative")
                + "</p>"
            )
            for edit in decision["edits"]:
                lines.append(
                    f"<p>Channel {edit['channel']} · {edit['hz']} Hz · at least {edit['minimum_reduction_db']:.2f} dB reduction through {edit['end_frame'] / decision['rate']:.1f} s</p>"
                )
        else:
            lines.append("<p>" + escape(decision["reason"]) + "</p>")
    outcomes = production.get("outcomes")
    if outcomes:
        lines.append(
            f"<p>Rechecked on the {escape(outcomes['stage'])} at the strongest original window. A lower reading cannot establish that distortion was repaired or words are clearer.</p>"
        )
        if outcomes["alert_count"]:
            lines.append(
                f"<h3>Original balance retained · {outcomes['alert_count']} stem warnings</h3><ul>"
            )
            for event in outcomes["alerts"]:
                channel = f" · channel {event['channel']}" if event["channel"] else ""
                lines.append(
                    f"<li>{event['start_s']:.3f}–{event['end_s']:.3f} s · {escape(event['issue'].replace('_', ' '))}{channel} · {event['before_db']:.2f} to {event['after_db']:.2f} dB</li>"
                )
            lines.append("</ul>")
    order = cues.get("listening_order", [])
    if order:
        lines.append("<h3>Listen here first</h3><ol>")
        for index in order:
            item = cues["findings"][index]
            lines.append(
                f'<li><a href="#cue-{index}">{item["strongest_window_s"]:.3f} s · {escape(item["track"])} · {escape(item["issue"].replace("_", " "))}</a> — {escape(item["suggested_check"])}</li>'
            )
        lines.append("</ol>")
    for index, item in enumerate(cues["findings"]):
        lines.append(
            f"<details id='cue-{index}'><summary>{item['start_s']:.2f}–{item['end_s']:.2f} s · {escape(item['track'])} · {escape(item['issue'].replace('_', ' '))}</summary>"
        )
        if outcomes:
            result = outcomes["windows"][index]
            value = "unavailable" if result["after"] is None else str(result["after"])
            band = item["evidence"].get("band_hz")
            detail = f" · {band[0]}–{band[1]} Hz" if band else ""
            lines.append(
                f"<p><strong>{escape(result['status'].capitalize())}</strong> · {result['start_s']:.3f}–{result['end_s']:.3f} s{detail} · {result['before']} → {escape(value)} {escape(result['unit'])}</p>"
            )
        lines.append(
            f"<p>Priority {escape(item['severity'])} · confidence {escape(item['confidence'])}</p><p>{escape(item['possible_cause'])}</p><strong>{escape(item['suggested_check'])}</strong></details>"
        )
    lines.append(
        "<h2>Playback simulations</h2><p>These checks use the retained version. Real device listening is still required.</p>"
    )
    lines.append(
        " · ".join(
            link(folder / name, name)
            for name in ("Mono.wav", "SmallSpeaker.wav", "Quiet.wav")
        )
    )
    if "playback" in production:
        playback = production["playback"]
        start = playback["start_frame"] / playback["rate"]
        duration = playback["frames"] / playback["rate"]
        lines.append(
            f"<p>Highest-energy excerpt · {start:.2f} to {start + duration:.2f} seconds. These filters illustrate playback conditions. They are approximate and are not loudness-matched comparisons.</p>"
        )
        for name, (description, cue) in PROFILES.items():
            record = playback["profiles"][name]
            path = folder / "Playback" / (name + ".wav")
            channels = "mono" if record["channels"] == 1 else "stereo"
            change = record["change_db"]
            note = (
                "Silent output"
                if record["silent"]
                else "Reference unavailable"
                if change is None
                else f"{change:+.2f} dB RMS versus direct playback"
            )
            if name == "StudioMonitors" and channels == "mono":
                description = "40 Hz high-pass on a mono source"
            lines.append(
                f"<details><summary>{escape(name)} · {channels} · {note}</summary><p>{escape(description)}. Peak trim {record['trim_db']:.2f} dB.</p><strong>{escape(cue)}</strong><p>{link(path, 'Open local WAV')}</p></details>"
            )
    lines.append(
        "<h2>Return to the previous version</h2><p>Keep the original inputs unchanged. To undo processing, return to those inputs. For mastering alone, use Premaster.wav. For a GarageBand session, close the edit copy and use restore_copy on that working path to create a fresh duplicate from the verified backup.</p>"
    )
    if "input_backups" in production:
        lines.append(
            "<h3>Verified input copies</h3><p>Use a fresh copy for further edits. These files share the production disk. Keep the entire folder private.</p>"
        )
        for role, sha in production["input_backups"].items():
            audio = folder / "Inputs" / (role + ".wav")
            lines.append(
                f"<p>{link(audio, role.title())} · SHA-256 <code>{escape(sha)}</code></p>"
            )
    if "input_backups" in production:
        lines.append(
            "<h3>Verify the audio delivery</h3><p>Keep the whole production folder together. Production.json lists relative file paths, sizes, WAV formats and SHA-256 checksums. Save the manifest hash separately and use verify_delivery after copying. GarageBand packages stay in their separate session folder.</p>"
        )
    if history := production.get("change_history"):
        import change_history

        log = folder / change_history.NAME
        lines.append(
            "<h2>Mix history</h2><p>"
            + link(log, "Open the change log")
            + f" · Runs {int(history['entries'])} · UTC</p>"
        )
        lines.append(
            "<table><tr><th>Time</th><th>Attempt</th><th>Decision and evidence</th><th>Check</th></tr>"
        )
        for raw in log.read_bytes().splitlines():
            run = change_history.summary(json.loads(raw))
            lines.append(
                "<tr><td>"
                + escape(run["at"])
                + "</td><td>"
                + escape(run["attempt"])
                + "</td><td>"
                + _run_details(run)
                + "</td><td>"
                + escape(run["technical_status"])
                + "</td></tr>"
            )
        lines.append("</table>")
    lines.append("<details><summary>Processing history · UTC</summary><ol>")
    for entry in production["history"]:
        lines.append(
            f"<li>{escape(entry['at'])} · {escape(entry['stage'].replace('_', ' '))}</li>"
        )
    lines.append("</ol></details>")
    lines.append(
        link(folder / "Production.json", "Production evidence")
        + " · "
        + link(review_dir / "Review.json", "Mastering evidence")
    )
    lines.append("</main></body></html>")
    path = folder / "Report.html"
    raw = "\n".join(lines).encode()
    with path.open("xb") as stream:
        stream.write(raw)
    if path.read_bytes() != raw:
        raise ValueError("Incomplete production report")
    return digest(path)
