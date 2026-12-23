#!/bin/sh
# Full dump, LEAST-READ FIRST: at each cycle, only the registers with the
# smallest attempt count in the database are dumped (all the never-read ones
# first, then all the 1-attempt ones, ...; register order kept within each
# group). The level is recomputed at each cycle, so never/rarely tried
# registers are covered first.
# Default period: 90 min. To change it: ./dump_least.sh 240
# Options: ./dump_least.sh 240 --exclude-dead
cd "$(dirname "$0")" || exit 1
ARGS="--least-first"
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
