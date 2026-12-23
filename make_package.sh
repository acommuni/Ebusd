#!/bin/sh
# Build the self-contained package (dist/ebusd-audit_vX.Y_YYYYMMDD.zip).
# Personal data (ebusd.conf.yaml, data/, logs/, archives) is NOT included.
cd "$(dirname "$0")" || exit 1
exec python3 make_package.py
