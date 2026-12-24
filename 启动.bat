@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
set PYTHONIOENCODING=utf-8
set PYTHONDONTWRITEBYTECODE=1
set "PY="
py -3 -c "import sys; assert sys.version_info >= (3, 8)" >nul 2>nul && set "PY=py -3"
if not defined PY for %%P in ("C:\Python314\python.exe" "C:\Python313\python.exe" "C:\Python312\python.exe" "C:\Python311\python.exe" "C:\Python310\python.exe" "%LOCALAPPDATA%\Programs\Python\Python314\python.exe" "%LOCALAPPDATA%\Programs\Python\Python313\python.exe" "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" "%LOCALAPPDATA%\Programs\Python\Python311\python.exe" "%LOCALAPPDATA%\Programs\Python\Python310\python.exe") do if not defined PY if exist %%P set "PY="%%~P""
if not defined PY python -c "import sys; assert sys.version_info >= (3, 8)" >nul 2>nul && set "PY=python"
if not defined PY (
  echo [%date% %time%] Python 3.8+ not found >> start_log.txt
  echo.
  echo Python 3.8+ not found.
  echo Install Python from https://www.python.org/ and tick "Add python.exe to PATH", then run this again.
  echo.
  pause
  exit /b 1
)
echo [%date% %time%] using %PY% >> start_log.txt
echo Using Python: %PY%
%PY% server.py
echo [%date% %time%] server exited, code %errorlevel% >> start_log.txt
echo.
echo The tool has stopped. If it did not open, see data\server_log.txt
pause
