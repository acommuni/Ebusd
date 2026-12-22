#!/bin/sh
# Decoding test suite (vectors from the official ebusd tests test_data.cpp)
cd "$(dirname "$0")" || exit 1
if command -v python3 >/dev/null 2>&1; then
    exec python3 test_decode.py
elif command -v python >/dev/null 2>&1; then
    exec python test_decode.py
fi
echo "Python 3 is required. Install it (e.g. 'sudo apt install python3')."
exit 1
