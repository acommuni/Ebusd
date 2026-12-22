@echo off
rem Dump de l'INTERSECTION des plages d'audit avec les registres reels :
rem seuls les registres ayant deja repondu (presents en base) situes dans les
rem plages d'audit sont dumptes -- aucune adresse morte.
rem Periode par defaut : 90 min. Pour la modifier : dump_live.bat 240
rem Options : dump_live.bat 240 --exclude-errors
cd /d %~dp0
set ARGS=--live-only
if not "%~1"=="" set ARGS=%ARGS% --minutes %~1
:loop
if not "%~2"=="" (set ARGS=%ARGS% %~2 & shift & goto :loop)
where python >nul 2>nul && (python dump_registres.py %ARGS% & goto :eof)
where py >nul 2>nul && (py -3 dump_registres.py %ARGS% & goto :eof)
echo Python 3 est requis. Installez-le depuis https://www.python.org/downloads/ en cochant "Add to PATH".
pause
