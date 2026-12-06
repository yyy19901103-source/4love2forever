@echo off
rem Voice Work Log - run with Python (no EXE needed)
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo .venv not found. Running setup.bat first ...
  call setup.bat
  if errorlevel 1 exit /b 1
)
set VWL_PAUSE_ON_ERROR=1
".venv\Scripts\python.exe" app.py %*
