#!/usr/bin/env bash
set -euo pipefail
umask 077
cd "$(dirname "$0")/.."
export PYTHONPATH="$PWD/src" SOCIALRSI_SANDBOX="${SOCIALRSI_SANDBOX:-docker}"
if [[ "$SOCIALRSI_SANDBOX" == linux ]]; then
    export SOCIALRSI_TOMSUP_PYTHON="${SOCIALRSI_TOMSUP_PYTHON:-$PWD/.cache/socialrsi-linux/rhs/bin/python}"
fi
py=.cache/socialrsi-linux/host/bin/python
[[ -x "$py" ]] || py=python
exec "$py" -B -m socialrsi.experiments.socialexec_study.qwen4 B "$@"
