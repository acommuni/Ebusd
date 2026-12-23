@echo off
rem Full dump, LEAST-READ FIRST: at each cycle, only the registers with the
rem smallest attempt count in the database are dumped (all the never-read
rem ones first, then all the 1-attempt ones, ...; register order kept within
rem each group). The level is recomputed at each cycle, so never/rarely tried
rem registers are covered first.
rem Default period: 90 min. To change it: dump_least.bat 240
rem Options: dump_least.bat 240 --exclude-dead
cd /d %~dp0
set ARGS=--least-first
if not "%~1"=="" set ARGS=%ARGS% --minutes %~1
:loop
if not "%~2"=="" (set ARGS=%ARGS% %~2 & shift & goto :loop)
where python >nul 2>nul && (python dump_registres.py %ARGS% & goto :eof)
where py >nul 2>nul && (py -3 dump_registres.py %ARGS% & goto :eof)
echo Python 3 is required. Install it from https://www.python.org/downloads/ checking "Add to PATH".
pause
