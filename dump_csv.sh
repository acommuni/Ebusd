#!/bin/sh
# Dump limited to the registers defined in the config CSV (no sweep, no audit ranges)
# Default period: 90 min. To change it: ./dump_csv.sh 240
# Options: ./dump_csv.sh 240 --exclude-errors
cd "$(dirname "$0")" || exit 1
ARGS="--csv-only"
if [ -n "$1" ]; then
    ARGS="$ARGS --minutes $1"
    shift
fi
for a in "$@"; do
    ARGS="$ARGS $a"
done
if command -v python3 >/dev/null 2>&1; then
    exec python3 dump_registres.py $ARGS
elif command -v python >/dev/null 2>&1; then
    exec python dump_registres.py $ARGS
fi
echo "Python 3 is required. Install it (e.g. 'sudo apt install python3')."
exit 1
