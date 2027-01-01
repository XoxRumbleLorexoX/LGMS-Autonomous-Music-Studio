#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
[[ "$(uname -s)" == Darwin ]] || { echo "macOS required"; exit 1; }
python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3,11) else "Python 3.11+ required")'
python3 fetch_upstreams.py
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m unittest discover -v
if [[ $# -gt 0 ]]; then
    xcode-select -p >/dev/null
    .venv/bin/python install_upstreams.py "$@"
fi
.venv/bin/python desktop.py
