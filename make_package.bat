@echo off
rem Build the self-contained package (dist\ebusd-audit_vX.Y_YYYYMMDD.zip):
rem code, wrappers, viewer + assets, ebusd CSV definitions, docs, example conf.
rem Personal data (ebusd.conf.yaml, data\, logs\, archives) is NOT included.
cd /d %~dp0
where python >nul 2>nul && (python make_package.py & goto :eof)
where py >nul 2>nul && (py -3 make_package.py & goto :eof)
echo Python 3 is required. Install it from https://www.python.org/downloads/ checking "Add to PATH".
pause
