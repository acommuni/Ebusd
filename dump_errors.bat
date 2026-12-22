@echo off
rem Dump limite aux registres apparus en erreur dans logs\dump_erreurs_*.csv
rem Fenetre par defaut : 24 h (fichiers dump_erreurs recents).
rem Usage : dump_errors.bat [minutes] [fenetre_heures]
rem   dump_errors.bat            -> 90 min de dump sur les registres en erreur des 24 dernieres heures
rem   dump_errors.bat 480 48     -> 8 h de dump, erreurs des 2 dernieres journees
cd /d %~dp0
set ARGS=--errors-only
if not "%~1"=="" set ARGS=%ARGS% --minutes %~1
if not "%~2"=="" set ARGS=%ARGS% --errors-window %~2
where python >nul 2>nul && (python dump_registres.py %ARGS% & goto :eof)
where py >nul 2>nul && (py -3 dump_registres.py %ARGS% & goto :eof)
echo Python 3 est requis. Installez-le depuis https://www.python.org/downloads/ en cochant "Add to PATH".
pause
