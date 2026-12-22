@echo off
rem viewer.py viewer (Python 3 required; https://www.python.org/downloads/; check "Add to PATH")
cd /d %~dp0
where python >nul 2>nul && (python viewer.py & goto :eof)
where py >nul 2>nul && (py -3 viewer.py & goto :eof)
echo Python 3 is required for the viewer.
echo Install it from https://www.python.org/downloads/ checking "Add to PATH".
pause
