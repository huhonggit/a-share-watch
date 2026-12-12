@echo off
setlocal
cd /d "%~dp0" || exit /b 1

set "BUILD_PYTHON=%~dp0.build-venv313\Scripts\python.exe"
if not exist "%BUILD_PYTHON%" (
    echo Missing .build-venv313. See README.md for Python 3.13 build setup. 1>&2
    exit /b 1
)
set "PYINSTALLER_CONFIG_DIR=%~dp0.build\pyinstaller-cache"
if exist ".build\%COMPUTERNAME%-affinity.txt" set /p "ASHARE_BUILD_AFFINITY="<".build\%COMPUTERNAME%-affinity.txt"

"%BUILD_PYTHON%" "%~dp0build_exe.py" %*
exit /b %errorlevel%
