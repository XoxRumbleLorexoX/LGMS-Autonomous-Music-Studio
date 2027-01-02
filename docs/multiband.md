# Control a bass swell without turning down the lead

Try this on an authorised working copy inside your local audio folder.

> Run multiband_compress on Mix.wav and save BassTrial.wav. Split at 180 Hz. Below the split use a −24 dBFS threshold, 2:1 ratio, 3 dB maximum cut, 20 ms attack and 150 ms release. Bypass the upper band. Show the reduction times and safety trim.

The equivalent MCP arguments are

```json
{
  "source": "Mix.wav",
  "destination": "BassTrial.wav",
  "crossovers_hz": [180],
  "bands": [
    {"threshold_db": -24, "ratio": 2, "max_cut_db": 3, "attack_ms": 20, "release_ms": 150},
    {"threshold_db": 0, "ratio": 1, "max_cut_db": 0, "attack_ms": 20, "release_ms": 150}
  ]
}
```

Choose the split for your material. Crossovers have a gradual slope. The offline filters run forward and backward and can smear sharp attacks. Compare the kick and bass at matched loudness before keeping a version.

Use 1–4 ascending splits at least 30 Hz apart, starting at 30 Hz or higher and ending at or below 48% of the sample rate. Supply one set of controls per band, low to high. The detector uses 5 ms windows linked across channels. The first 30 intervals above 0.5 dB of gain reduction appear in seconds. Peak cut is a control value, not a measured loudness change. The whole file may also receive an explicitly reported safety trim to keep sample peaks at or below 0.98 full scale.

Use mono or stereo integer PCM WAV, at least one second and at most 32 million channel samples. The tool verifies and writes a new 32-bit integer WAV. It leaves the source and existing outputs untouched. It does not edit a GarageBand track or apply processing automatically to queued mixes.
