@echo off
rem Visionneuse viewer.py (Python 3 requis ; https://www.python.org/downloads/ ; cochez "Add to PATH")
cd /d %~dp0
where python >nul 2>nul && (python viewer.py & goto :eof)
where py >nul 2>nul && (py -3 viewer.py & goto :eof)
echo Python 3 est requis pour la visionneuse.
echo Installez-le depuis https://www.python.org/downloads/ en cochant "Add to PATH".
pause
