# Capability evidence

Numbers follow features.json. Tested means a synthetic Linux exercise of the indicated scope. Mac routes await live testing. Partial indicates narrower functionality. No entry certifies live control.

| # | Area | Capability | Status | Implementation |
|---|---|---|---|---|
| 1 | Project | Launch | Mac untested | visualfart:gb_launch  |
| 2 | Project | Status | Mac untested | yuta:garageband_status  |
| 3 | Project | New project | partial | new_from_template verified copy of a saved local template only |
| 4 | Project | Open project | Mac untested | visualfart:gb_open_project  |
| 5 | Project | Save | Mac untested | visualfart:gb_save_project  |
| 6 | Project | Save as | tested | save_version saved package only |
| 7 | Project | Close | Mac untested | visualfart:gb_close_project save on close, discard prohibited |
| 8 | Project | List projects | tested | list_projects top-level folders |
| 9 | Project | Backup | tested | snapshot for projects, verified Inputs/ WAVs for new production passes |
| 10 | Project | Restore | tested | restore_copy / restore_inputs recover project copies and restore WAVs, room assets and editable LGMS sessions using a queue record or saved manifest hash on synthetic fixtures |
| 11 | Transport | Play | Mac untested | visualfart:gb_play  |
| 12 | Transport | Stop | Mac untested | visualfart:gb_stop  |
| 13 | Transport | Record | pending | -  |
| 14 | Transport | Rewind | Mac untested | visualfart:gb_go_to_beginning  |
| 15 | Transport | Seek | Mac untested | visualfart:gb_set_playhead  |
| 16 | Transport | Cycle | Mac untested | visualfart:gb_toggle_cycle  |
| 17 | Transport | Metronome | Mac untested | visualfart:gb_toggle_metronome  |
| 18 | Transport | Count in | Mac untested | visualfart:gb_toggle_count_in  |
| 19 | Transport | Undo | Mac untested | visualfart:gb_undo  |
| 20 | Transport | Redo | Mac untested | visualfart:gb_redo  |
| 21 | Tracks | List tracks | partial | inspect_project saved binary metadata tested on synthetic packages, live track list untested |
| 22 | Tracks | Select track | Mac untested | visualfart:gb_select_track  |
| 23 | Tracks | Add instrument | Mac untested | visualfart:gb_add_track  |
| 24 | Tracks | Add audio | Mac untested | visualfart:gb_add_track  |
| 25 | Tracks | Add drummer | Mac untested | visualfart:gb_add_track  |
| 26 | Tracks | Delete track | Mac untested | yuta:delete_track disabled by default, simulated saved-copy guards and mixer checks |
| 27 | Tracks | Mute | Mac untested | visualfart:gb_mute_selected_track  |
| 28 | Tracks | Solo | Mac untested | visualfart:gb_solo_selected_track  |
| 29 | Tracks | Rename | Mac untested | extao15:garageband_set_track rename by index in copy-enabled profile |
| 30 | Tracks | Duplicate | partial | yuta:duplicate_track_settings settings only, simulated readback, English Mac UI untested |
| 31 | Composition | Generate MIDI | tested | generate_midi  |
| 32 | Composition | Import MIDI | Mac untested | visualfart:gb_import_midi provider memory only, project insertion requires a separate action |
| 33 | Composition | Play note | Mac untested | visualfart:gb_play_note  |
| 34 | Composition | Play chord | Mac untested | visualfart:gb_play_chord  |
| 35 | Composition | Play sequence | Mac untested | visualfart:gb_play_sequence  |
| 36 | Composition | Record sequence | Mac untested | visualfart:gb_record_sequence  |
| 37 | Composition | Pitch bend | Mac untested | visualfart:gb_pitch_bend  |
| 38 | Composition | Control change | Mac untested | visualfart:gb_send_cc  |
| 39 | Composition | All notes off | Mac untested | visualfart:gb_all_notes_off  |
| 40 | Composition | Chord progression | partial | arrange_notes / region_arrangement fixed intervals, sustained chords and optional repeated eighth and sixteenth arpeggios on synthetic regions |
| 41 | Arrangement | MusicXML import | tested | extao15:garageband_score_to_midi  |
| 42 | Arrangement | Tab import | tested | extao15:garageband_tab_to_midi  |
| 43 | Arrangement | Score validation | tested | extao15:garageband_validate_score_spec  |
| 44 | Arrangement | Score conversion | tested | extao15:garageband_score_spec_to_midi  |
| 45 | Arrangement | Backing track | partial | extao15:garageband_arrange_tab_to_midi / region_arrangement / arrangement_copy tab accompaniment, separate MIDI and prepared .band slots on fixtures |
| 46 | Arrangement | Tempo | Mac untested | visualfart:gb_set_tempo  |
| 47 | Arrangement | Key | tested | arrange_score MIDI key signature only, live LCD untested |
| 48 | Arrangement | Time signature | tested | arrange_score MIDI meter only, live LCD untested |
| 49 | Arrangement | Section planning | tested | plan_sections / transition_map timed markers, section clips, grid and off-grid waveform repeats and level, balance and gap cues tested on synthetic WAVs |
| 50 | Arrangement | Variation generation | partial | arrange_notes / region_arrangement / arrangement_preferences seeded timing and velocity, sparse, driving and swing variants, separate synthetic guide comparisons |
| 51 | Sound | List instruments | Mac untested | yuta:list_sounds  |
| 52 | Sound | Set instrument | Mac untested | yuta:set_sound  |
| 53 | Sound | Search loops | Mac untested | yuta:search_loops  |
| 54 | Sound | Loop categories | Mac untested | yuta:list_loop_categories  |
| 55 | Sound | Export loops | partial | export_loop beat-aligned PCM WAV repeats tested, no Apple Loop metadata |
| 56 | Sound | AudioUnit discovery | partial | sound_inventory component files, fixture only |
| 57 | Sound | Preset discovery | partial | sound_inventory aupreset filenames, fixture only |
| 58 | Sound | Sound library | Mac untested | yuta:list_sounds  |
| 59 | Sound | Drum pattern | partial | generate_midi / region_arrangement / arrangement_copy three 4/4 patterns including triplet swing and four-bar fills, offline drum slot readback only |
| 60 | Sound | Layer instruments | tested | arrange_score multitrack MIDI |
| 61 | Mix | Volume | Mac untested | visualfart:gb_set_track_volume also yuta:set_mix with simulated slider readback tested |
| 62 | Mix | Pan | Mac untested | visualfart:gb_set_track_pan also yuta:set_mix with simulated slider readback tested |
| 63 | Mix | Master volume | Mac untested | visualfart:gb_set_master_volume  |
| 64 | Mix | EQ | tested | render_audio / dynamic_eq static shelves and linked downward dynamic bands on PCM |
| 65 | Mix | Compression | tested | render_audio / dynamic_eq / multiband_compress broadband, dynamic EQ and 2–5 complementary crossover bands on synthetic PCM |
| 66 | Mix | Reverb | tested | render_audio / convolution_reverb / room_comparison / room_preferences / prepare_room_session offline stereo room simulation and local impulse responses, editable return, matched comparisons, learned selection, dry fallback, portable room backups and interrupted worker recovery on synthetic PCM |
| 67 | Mix | Delay | tested | render_audio  |
| 68 | Mix | Saturation | tested | render_audio  |
| 69 | Mix | Sidechain | tested | duck_track / production_pass full-band ducking and vocal-controlled four-band attenuation on synthetic stems |
| 70 | Mix | Automation | partial | render_audio / production_pass / transition_preview / mix_stems / verify_stem_session / export_session_stems / verify_exported_stems editable stem gain curves, portable post-fader WAV sum checks, sample replay, fades, vocal ducking, step and repeat level previews on synthetic PCM, no live DAW lanes |
| 71 | Analysis | Peak | tested | analyze_wav  |
| 72 | Analysis | RMS | tested | analyze_wav  |
| 73 | Analysis | Clipping | tested | analyze_wav  |
| 74 | Analysis | DC offset | tested | analyze_wav  |
| 75 | Analysis | Duration | tested | analyze_wav  |
| 76 | Analysis | Sample rate | tested | analyze_wav  |
| 77 | Analysis | Channels | tested | analyze_wav  |
| 78 | Analysis | Stereo correlation | tested | profile / audition whole-track correlation and 25 ms stereo reversal, width and balance comparisons on synthetic level masters |
| 79 | Analysis | Loudness | tested | loudness  |
| 80 | Analysis | Spectrum | tested | profile  |
| 81 | Engineering | Dynamics | tested | profile  |
| 82 | Engineering | Phase | partial | profile / audition / diagnose_audio / align_captures / polarity_preview / drift_preview synthetic short dropout and mono cancellation checks, fixed delay, polarity and linear clock drift previews tested, real captures unverified |
| 83 | Engineering | Masking | partial | compare_versions / diagnose_audio / production_pass / stem_balance_review / balance_preferences same-band vocal overlap, measured full-track trim or section automation with optional personal cut limits, intelligibility unverified |
| 84 | Engineering | Reference comparison | tested | compare_versions / production_pass relative band levels and matched retained mix versus local reference on synthetic WAV inputs |
| 85 | Engineering | Stem separation | partial | separate_components harmonic and percussive only |
| 86 | Engineering | Noise detection | partial | pitch_trace / diagnose_audio / hum_preview / production_pass quiet decile estimate and stationary 50/60 Hz reduction previews on synthetic PCM, real recordings unverified |
| 87 | Engineering | True peak | tested | loudness  |
| 88 | Engineering | Tempo detection | tested | profile  |
| 89 | Engineering | Key detection | partial | profile / harmonic_map / diagnose_audio / production_pass 24 major and minor keys, triads and possible key changes on synthetic fixtures, real recordings unverified |
| 90 | Engineering | Pitch transcription | partial | pitch_trace / vocal_review / pitch_preview / timing_preview / vocal_edit_comparison / production_pass monophonic pitch estimates and guide-based pitch and phrase timing alternatives with matched dry backing comparisons on synthetic PCM, real voices unverified |
| 91 | Workflow | Export WAV | tested | render_audio  |
| 92 | Workflow | Export MP3 | tested | render_audio  |
| 93 | Workflow | Export AIFF | tested | render_audio  |
| 94 | Workflow | Export M4A | tested | render_audio  |
| 95 | Workflow | Compare versions | tested | compare_versions / blind_compare / room_comparison / transition_comparison / enqueue_transition_choice / enqueue_vocal_choice / vocal_revision_comparison / enqueue_stem_revision / stem_revision_comparison randomised PCM trials, replayed personal choices with decoded audio deduplication, verified comparison excerpts, cumulative stem checks, local replay before voting and rollback with matching transition, stem and vocal premasters plus editable dry fallback tested on synthetic inputs, live listening unverified |
| 96 | Workflow | Audit log | partial | invoke_tool / review_status / acceptance_status / verify_delivery / production_history SQLite stage histories and final manifest hashes, portable revision decisions, measurements and checksums, ballot, listener code and decoded audio checks, live tests pending |
| 97 | Workflow | Provider discovery | tested | studio_catalogue  |
| 98 | Workflow | Namespaced tools | tested | run_route  |
| 99 | Workflow | Approval gate | partial | invoke_tool local allowlist |
| 100 | Workflow | Health check | partial | desktop.py stdio probe |
| 101 | Advanced | Vocal generation | partial | vocal_harmony_preview synthetic vowel guide, queued MIDI delivery and blind harmony comparison tested on synthetic inputs, real takes unverified |
| 102 | Advanced | Harmony generation | partial | region_harmony / region_arrangement / project_arrangement_pass / vocal_harmony_preview synthetic chord-based edits, editable vocal thirds and simulated Mac exports, live verification pending |
| 103 | Advanced | Humanisation | tested | arrange_notes  |
| 104 | Advanced | Quantisation | tested | arrange_notes  |
| 105 | Advanced | Mastering | partial | master_bounce / export_master AIFF and WAV mastering with matched reviews, linked peak control and regression holds on synthetic PCM, live GarageBand export untested |
| 106 | Advanced | Iterative refinement | partial | audition / review_result up to two measured renders with matched previews and premaster fallback, listening approval required |
| 107 | Advanced | Render queue | partial | enqueue_review / enqueue_production / submission_status / render_queue Linux worker with durable request IDs, ranked automatic section revisions, portable previous and trial stem sessions, sample replay and one bounded restart before rendering or from a verified master, live DAW excluded |
| 108 | Advanced | Project snapshots | tested | snapshot / compare_session / verify_arrangement_copy verified copies and deterministic replay of prepared slots from a synthetic backup |
| 109 | Advanced | Logic adapter | partial | inspect_project read-only Logic-compatible package metadata, synthetic fixture |
| 110 | Advanced | REAPER adapter | partial | inspect_reaper read-only RPP track count, items and tempo, synthetic fixture |
