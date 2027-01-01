# LGMS Autonomous Music Studio

Use one local stdio MCP server to inspect GarageBand, work on verified project copies and process standalone WAVs. The Mac host still needs testing. See [installation and recovery](SETUP.md), [110-feature evidence](FEATURES.md) and [source licences](vendor/README.md).

The bundled Python bridge starts on demand. The optional macOS installer builds visualfart and yuta, plus svedki when requested. The rafaqat alias points to the same revision as svedki. No public listener or paid model is required.

The working copy guard applies to commands routed through studio.py. Do not expose the underlying servers separately or give them private recordings. Tool results can include metadata such as file paths and track names. Keep the generated ZIP private.

See the [production agent goal and release checks](PRODUCTION_GOAL.md) for the target workflow, remaining gaps and the current release_check tool.

For owner-started background processing of WAV and AIFF exports, see [the local queue and stop controls](SETUP.md#unattended-local-audio-reviews).

[One-pass production goal and acceptance benchmark](ONE_PASS_GOAL.md) · [Production and listening workflow](SETUP.md#one-pass-production-checks)
