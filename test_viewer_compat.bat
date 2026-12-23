@echo off
rem Viewer compatibility synthetic tests (temporary CSV/SQLite, mocked socket)
cd /d %~dp0
where python >nul 2>nul && (python test_viewer_compat.py & goto :eof)
where py >nul 2>nul && (py -3 test_viewer_compat.py & goto :eof)
echo Python 3 is required. Install it from https://www.python.org/downloads/ checking "Add to PATH".
pause
