@echo off
rem Dump limite a la liste explicite de registres definie dans ebusd.conf.yaml
rem   section "dump: registers:" (ex. 6847 flame_power_kw, 7647 ext_temp, 0120 heating_status)
rem Periode par defaut : 90 min. Pour la modifier : dump_list.bat 240
rem Options : dump_list.bat 240 --exclude-errors
cd /d %~dp0
set ARGS=--list
if not "%~1"=="" set ARGS=%ARGS% --minutes %~1
:loop
if not "%~2"=="" (set ARGS=%ARGS% %~2 & shift & goto :loop)
where python >nul 2>nul && (python dump_registres.py %ARGS% & goto :eof)
where py >nul 2>nul && (py -3 dump_registres.py %ARGS% & goto :eof)
echo Python 3 est requis. Installez-le depuis https://www.python.org/downloads/ en cochant "Add to PATH".
pause
