@echo off
setlocal
cd /d "%~dp0"
title Saathi

REM ---- 1. Find Python (the py launcher is installed by python.org)
set "PY="
py -3 --version >nul 2>nul && set "PY=py -3"
if not defined PY (
  python --version >nul 2>nul && set "PY=python"
)
if not defined PY (
  echo.
  echo  Python was not found on this laptop.
  echo  Install it from https://www.python.org/downloads/
  echo  and tick "Add python.exe to PATH" on the first screen of the installer.
  echo.
  pause
  exit /b 1
)

REM ---- 2. One-time install of the app's packages
if not exist ".venv\Scripts\python.exe" (
  echo  First-time setup: installing Saathi. This takes 2 to 5 minutes...
  %PY% -m venv .venv
  if errorlevel 1 (
    echo  Could not create the Python environment. See the troubleshooting table in the guide.
    pause
    exit /b 1
  )
)
call ".venv\Scripts\activate.bat"
python -m pip install -q --disable-pip-version-check -r requirements.txt
if errorlevel 1 (
  echo.
  echo  Installing packages failed. Check the internet connection and run run.bat again.
  pause
  exit /b 1
)

REM ---- 3. Settings file with the Gemini key
if not exist ".env" (
  copy ".env.example" ".env" >nul
  echo.
  echo  Notepad will open now. Paste your Gemini key in place of paste-your-key-here,
  echo  press Ctrl+S to save, close Notepad, then double-click run.bat again.
  echo.
  notepad ".env"
  pause
  exit /b 0
)
findstr /c:"paste-your-key-here" ".env" >nul
if not errorlevel 1 (
  echo.
  echo  The Gemini key has not been added yet. Notepad will open:
  echo  paste the key in place of paste-your-key-here, save with Ctrl+S, close Notepad,
  echo  then double-click run.bat again.
  echo.
  notepad ".env"
  pause
  exit /b 0
)

REM ---- 4. Start Saathi
echo.
echo  Starting Saathi. When you see "Saathi is running", open Google Chrome and go to:
echo      http://127.0.0.1:8000
echo  Keep this window open while you use Saathi. Close it to stop Saathi.
echo.
python -m app.main
echo.
echo  Saathi has stopped.
pause
