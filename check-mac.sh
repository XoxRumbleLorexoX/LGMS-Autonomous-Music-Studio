#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
source ./mac-env.sh
"$LGMS_PYTHON" doctor.py --full "$@"
"$LGMS_PYTHON" fetch_upstreams.py
