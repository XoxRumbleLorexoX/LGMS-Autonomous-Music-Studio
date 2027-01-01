#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
[[ "$(uname -s)" == Darwin ]] || { echo "macOS required"; exit 1; }
source ./mac-env.sh
if [[ $# -gt 0 ]]; then
    case " $* " in
        *" --svedki "*) "$LGMS_PYTHON" doctor.py --full --svedki ;;
        *) "$LGMS_PYTHON" doctor.py --full ;;
    esac
else
    "$LGMS_PYTHON" doctor.py
fi
"$LGMS_PYTHON" fetch_upstreams.py
"$LGMS_PYTHON" -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m unittest discover -v
if [[ $# -gt 0 ]]; then
    xcode-select -p >/dev/null
    .venv/bin/python install_upstreams.py "$@"
    .venv/bin/python desktop.py --require-visualfart
else
    .venv/bin/python desktop.py
fi
