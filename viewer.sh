#!/bin/sh
# viewer.py viewer (Python 3 required)
cd "$(dirname "$0")" || exit 1
if command -v python3 >/dev/null 2>&1; then
    exec python3 viewer.py
elif command -v python >/dev/null 2>&1; then
    exec python viewer.py
fi
echo "Python 3 is required for the viewer."
echo "Install it (e.g. 'sudo apt install python3')."
exit 1
