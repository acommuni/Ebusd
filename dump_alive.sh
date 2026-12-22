#!/bin/sh
# Full dump EXCLUDING unimplemented registers: registers that never
# answered a real value and received dump.dead_count (ebusd.conf.yaml)
# "0100" answers (empty answer: device alive but no data) are skipped.
# Requires a previous full dump in the database to know which registers are dead.
# Default period: 90 min. To change it: ./dump_alive.sh 240
# Options: ./dump_alive.sh 240 --exclude-errors
cd "$(dirname "$0")" || exit 1
ARGS="--exclude-dead"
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
