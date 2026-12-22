#!/bin/sh
# Dump limited to registers that went in error in logs/dump_erreurs_*.csv
# Default window: 24 h (recent dump_erreurs files).
# Usage: ./dump_errors.sh [minutes] [window_hours]
#   ./dump_errors.sh            -> 90 min dump over registers in error in the last 24 hours
#   ./dump_errors.sh 480 48     -> 8 h dump, errors from the last 2 days
cd "$(dirname "$0")" || exit 1
ARGS="--errors-only"
if [ -n "$1" ]; then
    ARGS="$ARGS --minutes $1"
fi
if [ -n "$2" ]; then
    ARGS="$ARGS --errors-window $2"
fi
if command -v python3 >/dev/null 2>&1; then
    exec python3 dump_registres.py $ARGS
elif command -v python >/dev/null 2>&1; then
    exec python dump_registres.py $ARGS
fi
echo "Python 3 is required. Install it (e.g. 'sudo apt install python3')."
exit 1
