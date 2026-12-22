@echo off
rem Full dump EXCLUDING unimplemented registers: registers that never
rem answered a real value and received dump.dead_count (ebusd.conf.yaml)
rem "0100" answers (empty answer: device alive but no data) are skipped.
rem Requires a previous full dump in the database to know which registers are dead.
rem Default period: 90 min. To change it: dump_alive.bat 240
rem Options: dump_alive.bat 240 --exclude-errors
cd /d %~dp0
set ARGS=--exclude-dead
if not "%~1"=="" set ARGS=%ARGS% --minutes %~1
:loop
if not "%~2"=="" (set ARGS=%ARGS% %~2 & shift & goto :loop)
where python >nul 2>nul && (python dump_registres.py %ARGS% & goto :eof)
where py >nul 2>nul && (py -3 dump_registres.py %ARGS% & goto :eof)
echo Python 3 is required. Install it from https://www.python.org/downloads/ checking "Add to PATH".
pause
