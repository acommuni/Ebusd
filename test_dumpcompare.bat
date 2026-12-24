rem Multi-dump comparison synthetic tests (temporary SQLite only, no ebusd access)
cd /d %~dp0
where python >nul 2>nul && (python test_dumpcompare.py & goto :eof)
where py >nul 2>nul && (py -3 test_dumpcompare.py & goto :eof)
echo Python 3 is required. Install it from https://www.python.org/downloads/ checking "Add to PATH".
pause
