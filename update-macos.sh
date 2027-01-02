#!/bin/bash
# Run from an existing, trusted Git installation. Never repackage the plugin.
set -euo pipefail
cd "$(dirname "$0")"
[[ -x .venv/bin/python ]] || { echo "Run the installer first."; exit 1; }
source ./mac-env.sh
exec .venv/bin/python update_studio.py "$@"
