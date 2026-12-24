# Multi-dump comparison synthetic tests (temporary SQLite only, no ebusd access)
cd "$(dirname "$0")" || exit 1
if command -v python3 >/dev/null 2>&1; then
    exec python3 test_dumpcompare.py
elif command -v python >/dev/null 2>&1; then
    exec python test_dumpcompare.py
fi
echo "Python 3 is required. Install it (e.g. 'sudo apt install python3')."
exit 1
