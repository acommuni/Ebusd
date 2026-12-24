@echo off
setlocal
rem Rebuild session/cycle links from existing CSV logs and SQLite measurements.
rem Dry-run by default. Add --apply only after reviewing the report.
rem   reimport_sessions.bat --only 20261222-162656
rem   reimport_sessions.bat --apply --only 20261222-162656
rem All arguments are forwarded unchanged to reimport_sessions.py.
cd /d "%~dp0"
where python >nul 2>nul && goto python
where py >nul 2>nul && goto py

echo Python 3 is required. Install it from https://www.python.org/downloads/ checking "Add to PATH".
pause
exit /b 1

:python
python reimport_sessions.py %*
exit /b %errorlevel%

:py
py -3 reimport_sessions.py %*
exit /b %errorlevel%
