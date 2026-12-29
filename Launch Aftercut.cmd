@echo off
setlocal
title Aftercut Pro Local Launcher

curl.exe --silent --fail --noproxy "*" --max-time 2 "http://127.0.0.1:8766/api/health" | findstr /c:"Aftercut Pro" >nul 2>&1
if not errorlevel 1 (
  start "" "http://127.0.0.1:8766/"
  exit /b 0
)

pushd "%~dp0"

where python >nul 2>&1
if errorlevel 1 (
  echo.
  echo [ERROR] Python 3.10+ nahi mila.
  echo Install karo: https://www.python.org/downloads/
  echo Install karte waqt "Add Python to PATH" tick zaroor karna.
  echo.
  pause
  popd
  exit /b 1
)

where ffmpeg >nul 2>&1
if errorlevel 1 (
  if not exist "bin\ffmpeg.exe" (
    echo.
    echo [NOTE] FFmpeg nahi mila. Video render karne ke liye ek baar run karo:
    echo   winget install Gyan.FFmpeg
    echo.
  )
)

echo Starting Aftercut Pro at http://127.0.0.1:8766 ...
python -B app.py --open
set "AFTERCUT_EXIT=%ERRORLEVEL%"
popd
if not "%AFTERCUT_EXIT%"=="0" (
  echo.
  echo Aftercut Pro band ho gaya (exit code %AFTERCUT_EXIT%).
  pause
)
exit /b %AFTERCUT_EXIT%

