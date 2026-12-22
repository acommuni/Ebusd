@echo off
rem Dump of the INTERSECTION of audit ranges with real registers:
rem only registers that already answered (present in the database) within the
rem audit ranges are dumped -- no dead address.
rem Default period: 90 min. To change it: dump_live.bat 240
rem Options: dump_live.bat 240 --exclude-errors
cd /d %~dp0
set ARGS=--live-only
if not "%~1"=="" set ARGS=%ARGS% --minutes %~1
:loop
if not "%~2"=="" (set ARGS=%ARGS% %~2 & shift & goto :loop)
where python >nul 2>nul && (python dump_registres.py %ARGS% & goto :eof)
where py >nul 2>nul && (py -3 dump_registres.py %ARGS% & goto :eof)
echo Python 3 is required. Install it from https://www.python.org/downloads/ checking "Add to PATH".
pause
