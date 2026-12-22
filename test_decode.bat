@echo off
rem Suite de tests du decodage (vecteurs issus des tests officiels ebusd test_data.cpp)
cd /d %~dp0
where python >nul 2>nul && (python test_decode.py & goto :eof)
where py >nul 2>nul && (py -3 test_decode.py & goto :eof)
echo Python 3 est requis. Installez-le depuis https://www.python.org/downloads/ en cochant "Add to PATH".
pause
