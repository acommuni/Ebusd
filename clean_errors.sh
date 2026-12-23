#!/bin/sh
# List the communication errors stored in the database (nothing deleted).
# To delete them: ./clean_errors.sh --clean   (backup CSV written first)
cd "$(dirname "$0")" || exit 1
exec python3 clean_errors.py "$@"
