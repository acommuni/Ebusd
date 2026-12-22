#!/bin/sh
# Dump limited to the explicit register list defined in ebusd.conf.yaml
#   section "dump: registers:" (e.g. 6847 flame_power_kw, 7647 ext_temp, 0120 heating_status)
# Default period: 90 min. To change it: ./dump_list.sh 240
# Options: ./dump_list.sh 240 --exclude-errors
cd "$(dirname "$0")" || exit 1
ARGS="--list"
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
