@echo off
rem Clip Creator launcher for running from source.
rem Creates a private .venv on first run, reinstalls packages only when
rem requirements.txt changes, then starts the server and opens the browser.
setlocal
cd /d "%~dp0"

set "VENV=%~dp0.venv"
set "VPY=%VENV%\Scripts\python.exe"

if exist "%VPY%" goto :have_venv

echo [setup] Creating virtual environment in .venv ...
set "BASE_PY="
py -3 --version >nul 2>nul && set "BASE_PY=py -3"
if not defined BASE_PY (
    python --version >nul 2>nul && set "BASE_PY=python"
)
if not defined BASE_PY goto :no_python
%BASE_PY% -m venv "%VENV%"
if errorlevel 1 goto :fail

:have_venv
rem Install only when requirements.txt differs from the copy saved after the last install.
fc /b requirements.txt "%VENV%\requirements.installed" >nul 2>nul
if not errorlevel 1 goto :deps_ok
echo [setup] Installing requirements (first run can take a minute) ...
"%VPY%" -m pip install -q -r requirements.txt
if errorlevel 1 goto :fail
copy /y requirements.txt "%VENV%\requirements.installed" >nul

:deps_ok
if exist "ffmpeg\bin\ffmpeg.exe" goto :ffmpeg_ok
where ffmpeg >nul 2>nul || echo [warn] FFmpeg not found. Put ffmpeg.exe and ffprobe.exe in ffmpeg\bin (see README).
:ffmpeg_ok

echo [start] Starting Clip Creator. Close this window to stop the server.
"%VPY%" launcher.py
if errorlevel 1 goto :fail
exit /b 0

:no_python
echo [error] Python 3 was not found.
echo         Install it from https://www.python.org/downloads/ and tick
echo         "Add python.exe to PATH", then run start.bat again.
pause
exit /b 1

:fail
echo.
echo [error] Setup or startup failed. See the messages above.
pause
exit /b 1
