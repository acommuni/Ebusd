@echo off
rem Dump limited to the hunt list stored in the database (hunt table,
rem   maintained by the viewer Hunt view: add registers with + Add)
rem Default period: 90 min. To change it: dump_hunt.bat 240
rem Options: dump_hunt.bat 240 --exclude-errors
cd /d %~dp0
set ARGS=--hunt
if not "%~1"=="" set ARGS=%ARGS% --minutes %~1
:loop
if not "%~2"=="" (set ARGS=%ARGS% %~2 & shift & goto :loop)
where python >nul 2>nul && (python dump_registres.py %ARGS% & goto :eof)
where py >nul 2>nul && (py -3 dump_registres.py %ARGS% & goto :eof)
echo Python 3 is required. Install it from https://www.python.org/downloads/ checking "Add to PATH".
pause
