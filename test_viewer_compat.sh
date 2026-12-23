#!/bin/sh
# Viewer compatibility synthetic tests (temporary CSV/SQLite, mocked socket)
cd "$(dirname "$0")" || exit 1
if command -v python3 >/dev/null 2>&1; then
    exec python3 test_viewer_compat.py
elif command -v python >/dev/null 2>&1; then
    exec python test_viewer_compat.py
fi
echo "Python 3 is required. Install it (e.g. 'sudo apt install python3')."
exit 1
