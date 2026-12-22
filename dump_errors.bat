@echo off
rem Dump limited to registers that went in error in logs\dump_erreurs_*.csv
rem Default window: 24 h (recent dump_erreurs files).
rem Usage: dump_errors.bat [minutes] [window_hours]
rem   dump_errors.bat            -> 90 min dump over registers in error in the last 24 hours
rem   dump_errors.bat 480 48     -> 8 h dump, errors from the last 2 days
cd /d %~dp0
set ARGS=--errors-only
if not "%~1"=="" set ARGS=%ARGS% --minutes %~1
if not "%~2"=="" set ARGS=%ARGS% --errors-window %~2
where python >nul 2>nul && (python dump_registres.py %ARGS% & goto :eof)
where py >nul 2>nul && (py -3 dump_registres.py %ARGS% & goto :eof)
echo Python 3 is required. Install it from https://www.python.org/downloads/ checking "Add to PATH".
pause
