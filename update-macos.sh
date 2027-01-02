#!/bin/bash
# Run from an existing, trusted Git installation. Never repackage the plugin.
set -euo pipefail
cd "$(dirname "$0")"
if [[ "${1:-}" == --recover && "$#" == 1 ]]; then
    checkpoint="$(git rev-parse --absolute-git-dir)/lgms-recovery"
    if [[ -d "$checkpoint" && ! -L "$checkpoint" && ! -L "$checkpoint/original" && -x "$checkpoint/original/bin/python" ]]; then
        exec "$checkpoint/original/bin/python" -B update_studio.py --recover
    fi
fi
[[ -x .venv/bin/python ]] || { echo "Run the installer first."; exit 1; }
source ./mac-env.sh
exec .venv/bin/python update_studio.py "$@"
