@echo off
rem List the communication errors stored in the database (nothing deleted).
rem To delete them: clean_errors.bat --clean   (backup CSV written first, confirmation asked)
rem Period filter:  clean_errors.bat --from 2026-12-23
cd /d %~dp0
where python >nul 2>nul && (python clean_errors.py %* & goto :eof)
where py >nul 2>nul && (py -3 clean_errors.py %* & goto :eof)
echo Python 3 is required. Install it from https://www.python.org/downloads/ checking "Add to PATH".
pause
