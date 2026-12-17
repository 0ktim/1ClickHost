@echo off
setlocal
cd /d "%~dp0" || goto directory_error
title 1ClickHost

set "BASE_PY="
python -c "import sys; raise SystemExit(0 if sys.version_info >= (3,11) else 1)" >nul 2>&1
if not errorlevel 1 goto use_python

py -3.11 -c "import sys; raise SystemExit(0 if sys.version_info >= (3,11) else 1)" >nul 2>&1
if not errorlevel 1 goto use_py311

py -3.12 -c "import sys; raise SystemExit(0 if sys.version_info >= (3,11) else 1)" >nul 2>&1
if not errorlevel 1 goto use_py312

py -3 -c "import sys; raise SystemExit(0 if sys.version_info >= (3,11) else 1)" >nul 2>&1
if not errorlevel 1 goto use_py3

python3 -c "import sys; raise SystemExit(0 if sys.version_info >= (3,11) else 1)" >nul 2>&1
if not errorlevel 1 goto use_python3

echo Python 3.11 or newer could not be started.
echo Install Python from https://www.python.org/downloads/windows/ and try again.
pause
exit /b 1

:use_python
set "BASE_PY=python"
goto bootstrap
:use_py311
set "BASE_PY=py -3.11"
goto bootstrap
:use_py312
set "BASE_PY=py -3.12"
goto bootstrap
:use_py3
set "BASE_PY=py -3"
goto bootstrap
:use_python3
set "BASE_PY=python3"

:bootstrap
%BASE_PY% "%~dp0bootstrap.py" %*
if errorlevel 1 (
  echo.
  pause
  exit /b 1
)
exit /b 0

:directory_error
echo 1ClickHost could not access its project folder.
echo Path: "%~dp0"
pause
exit /b 1
