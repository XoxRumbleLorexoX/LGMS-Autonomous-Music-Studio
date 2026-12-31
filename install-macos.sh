#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
[[ "$(uname -s)" == Darwin ]] || { echo "macOS required"; exit 1; }
python3 -c 'import sys; assert sys.version_info >= (3,11)'
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m unittest discover -v
echo "Configure providers.local.json using providers.example.json; then launch .venv/bin/python studio.py"
