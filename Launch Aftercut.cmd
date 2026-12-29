@echo off
setlocal
title Aftercut Pro Desktop Launcher

pushd "%~dp0"

set "PY_CMD="
where py >nul 2>&1 && set "PY_CMD=py -3"
if not defined PY_CMD (
  where python >nul 2>&1 && set "PY_CMD=python"
)

if not defined PY_CMD (
  echo.
  echo [ERROR] Python 3.10+ not found.
  echo Install from: https://www.python.org/downloads/
  echo Make sure to check "Add Python to PATH" during setup.
  echo.
  pause
  popd
  exit /b 1
)

where ffmpeg >nul 2>&1
if errorlevel 1 (
  if not exist "bin\ffmpeg.exe" (
    echo.
    echo [NOTE] FFmpeg not found. For local video rendering, run once:
    echo   winget install Gyan.FFmpeg
    echo.
  )
)

echo Launching Aftercut Pro as a desktop app window...
%PY_CMD% -B app.py --app
set "AFTERCUT_EXIT=%ERRORLEVEL%"
popd
if not "%AFTERCUT_EXIT%"=="0" (
  echo.
  echo Aftercut Pro exited with code %AFTERCUT_EXIT%.
  pause
)
exit /b %AFTERCUT_EXIT%
