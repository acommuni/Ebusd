@echo off
rem Decoding test suite (vectors from the official ebusd tests test_data.cpp)
cd /d %~dp0
where python >nul 2>nul && (python test_decode.py & goto :eof)
where py >nul 2>nul && (py -3 test_decode.py & goto :eof)
echo Python 3 is required. Install it from https://www.python.org/downloads/ checking "Add to PATH".
pause
